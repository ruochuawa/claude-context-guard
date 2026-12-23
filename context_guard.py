"""Context budget hook for VS Code and the Claude desktop app. Standard library; no model, network, or transcript writes.

Uses the latest model request's input + cache read/write + generated output, never
cumulative session token totals. Incoming text/tool results reserve a conservative
UTF-8 byte budget (not an exact tokenizer count). Hard stops latch until compaction.
"""
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import uuid

# (提醒线, 暂停线)，单位是 token，按自己的模型和习惯改。
# The desktop app starts each conversation about 25k tokens higher than VS Code, so it gets more room.
LIMITS=(150_000,250_000)
DESKTOP_LIMITS=(250_000,350_000)
# 不想管的文件夹写在这里，例如 (r'C:\bots\my-bot',)。在这些文件夹里运行的对话不受限制。
EXCLUDED_DIRS=()
RECOVERY={'/compact','/clear','/new','/context','/usage','/cost','/hooks','/config','/exit','/quit','/help'}
EVENTS={'UserPromptSubmit','PostToolBatch','PostCompact'}


def within(path,root):
    try:path.resolve().relative_to(Path(root).resolve());return True
    except (ValueError,OSError):return False


def usage_fields(usage):
    def count(key):
        value=usage.get(key,0)
        return value if type(value) is int and 0<=value<10**12 else 0
    if 'prompt_tokens' in usage:return {'input_tokens':count('prompt_tokens'),'output_tokens':count('completion_tokens'),'cache_read_input_tokens':0,'cache_creation_input_tokens':0}
    return {key:count(key) for key in ('input_tokens','cache_read_input_tokens','cache_creation_input_tokens','output_tokens')}


def usage_size(usage):return sum(usage_fields(usage).values())


def text_bytes(value):
    if isinstance(value,str):return len(value.encode('utf-8'))
    if isinstance(value,list):return sum(text_bytes(item) for item in value)
    if isinstance(value,dict):
        # Image/base64 payloads are not plain text token budgets.
        if value.get('type') in ('image','image_url'):return 0
        if value.get('type')=='text':return text_bytes(value.get('text',''))
        # Agent/structured tool responses carry metadata (subagent transcript, usage...) that never enters
        # the model context; only their content does (seen once: a web-fetch subagent's metadata latched a 64k session).
        if 'content' in value:return text_bytes(value.get('content'))
        return len(json.dumps(value,ensure_ascii=False).encode('utf-8'))
    return 0


def load_state(path):
    try:
        value=json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}


def save_state(path,state):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        temporary.write_text(json.dumps(state),encoding='utf-8')
        temporary.replace(path)
    finally:
        if temporary.exists():temporary.unlink()


def scan(transcript,state):
    """Incrementally read only complete JSONL records; do not export text or arguments."""
    stat=transcript.stat();file_id=[stat.st_dev,stat.st_ino]
    if state.get('file_id')!=file_id or state.get('offset',0)>stat.st_size or (state.get('offset')==stat.st_size and state.get('mtime_ns')!=stat.st_mtime_ns):
        state={'desktop':True} if state.get('desktop') else {}  # a new or replaced transcript stays in scope
    offset=state.get('offset',0)
    state.setdefault('observed',0)
    state.setdefault('vscode',False)
    with transcript.open('rb') as source:
        source.seek(offset)
        while True:
            before=source.tell();line=source.readline()
            if not line:break
            if not line.endswith(b'\n'):source.seek(before);break
            try:row=json.loads(line)
            except (ValueError,UnicodeError):continue
            if not isinstance(row,dict):continue
            entrypoint=row.get('entrypoint')
            if entrypoint=='claude-vscode':state['vscode']=True
            if row.get('type')=='system' and row.get('subtype')=='compact_boundary':
                state.update(observed=0,message_id=None,usage={},warned=False,latched=False)
            if row.get('type')!='assistant':continue
            message=row.get('message') or {}
            usage=message.get('usage') if isinstance(message,dict) else None
            if not isinstance(usage,dict):continue
            size=usage_size(usage)
            if not size:continue  # synthetic/no-usage messages do not erase known context
            identity=message.get('id') or row.get('uuid')
            counters=usage_fields(usage)
            if identity and identity==state.get('message_id'):
                counters={key:max(value,state.get('usage',{}).get(key,0)) for key,value in counters.items()}
                state['observed']=sum(counters.values())  # streaming fragments, not new calls
            else:
                state['observed']=size;state['message_id']=identity
            state['usage']=counters
        state['offset']=source.tell()
    state.update(file_id=file_id,mtime_ns=stat.st_mtime_ns)
    return state


def blocked(event,reason):
    if event=='UserPromptSubmit':
        return {'decision':'block','reason':reason,'hookSpecificOutput':{
            'hookEventName':event,'suppressOriginalPrompt':True}}
    return {'continue':False,'stopReason':reason,'systemMessage':reason}


def evaluate(payload,home,entrypoint=None):
    event=payload.get('hook_event_name')
    if event not in EVENTS:return {}
    cwd=payload.get('cwd')
    if isinstance(cwd,str) and any(within(Path(cwd),root) for root in EXCLUDED_DIRS):return {}
    raw=payload.get('transcript_path')
    if not isinstance(raw,str) or not raw:return {}
    transcript=Path(raw)
    if not within(transcript,home/'projects'):return {}
    key=hashlib.sha256(str(transcript.resolve()).casefold().encode()).hexdigest()[:24]
    state_path=home/'context-guard-state'/(key+'.json')
    state=load_state(state_path)
    if transcript.exists():state=scan(transcript,state)
    else:state={}
    if entrypoint=='claude-vscode':state['vscode']=True
    # Desktop sessions join at a user message, so a turn already running when the guard is installed is not cut.
    if entrypoint=='claude-desktop' and event=='UserPromptSubmit':state['desktop']=True
    if not (state.get('vscode') or state.get('desktop')):return {}  # CLI/headless apps are out of scope
    # The app running this turn decides; a conversation can be opened in one app and continued in the other.
    in_desktop=entrypoint=='claude-desktop' if entrypoint else bool(state.get('desktop'))
    WARN,HARD=DESKTOP_LIMITS if in_desktop else LIMITS
    if event=='PostCompact':
        state.update(observed=0,message_id=None,usage={},warned=False,latched=False)
        if transcript.exists():state['offset']=transcript.stat().st_size
        save_state(state_path,state)
        return {}
    prompt=payload.get('prompt','')
    if event=='UserPromptSubmit' and isinstance(prompt,str) and prompt.strip().split(maxsplit=1)[:1] and prompt.strip().split(maxsplit=1)[0] in RECOVERY:
        save_state(state_path,state)
        return {}  # compaction may need one expensive summary call; never lock out recovery
    observed=state.get('observed',0)
    pending=0
    if event=='UserPromptSubmit':pending=text_bytes(prompt)
    elif event=='PostToolBatch':
        calls=payload.get('tool_calls') or []
        if isinstance(calls,list):pending=sum(text_bytes(call.get('tool_response')) for call in calls if isinstance(call,dict))
    budget=observed+pending
    # Latch only on the model's own reported context. A byte estimate alone (UTF-8: 3 bytes per Chinese char)
    # may stop a single oversized prompt, but never locks the session, and never stops a tool batch:
    # the next model call reports the real size and the hard stop applies then.
    estimate_only=observed<HARD and not state.get('latched')
    if budget>=HARD and estimate_only and event=='PostToolBatch':
        state.update(last_action='allowed',checked_at=time.time());save_state(state_path,state)
        message=f'上下文护栏提醒：最近模型上下文约 {observed:,} token，本批工具结果按字节估算 {pending:,}，可能接近 {HARD:,} 暂停线。别再读大文件；做完手头这一步就写交接文档，请用户 /compact。'
        return {'systemMessage':message,'hookSpecificOutput':{'hookEventName':event,'additionalContext':message}}
    if state.get('latched') or budget>=HARD:
        state.update(latched=not estimate_only,last_action='blocked',checked_at=time.time())
        save_state(state_path,state)
        reason=(f'上下文护栏已强制结束：最近模型上下文约 {observed:,} token，'
                + (f'本次新增文本/工具结果另预留 {pending:,} 字节的保守预算，' if pending else '')
                + f'达到或曾达到 {HARD:,} 预算。请先执行 /compact，或简短交接后新开对话；不会自动删除聊天或代码。')
        return blocked(event,reason)
    state.update(last_action='allowed',checked_at=time.time())
    if budget>=WARN and not state.get('warned'):
        state['warned']=True;save_state(state_path,state)
        message=f'上下文护栏提醒：最近模型上下文约 {observed:,} token；当前保守预算 {budget:,}，已到 {WARN:,} 提醒线，{HARD:,} 将暂停。规则：现在就先写交接文档（项目里已有就更新，没有就新建），写完在回复里明确提醒用户“已到 {WARN//10_000} 万，交接文档已写好，在哪个文件”，并请用户 /compact 或新开对话；不再开新任务，手头没做完的写进交接文档。'
        return {'systemMessage':message,'hookSpecificOutput':{'hookEventName':event,'additionalContext':message}}
    if budget<WARN:state['warned']=False
    save_state(state_path,state)
    return {}


def claude_home():
    return Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home()/'.claude')


def main():
    payload={}
    try:
        payload=json.load(sys.stdin)
        if not isinstance(payload,dict):raise ValueError()
        result=evaluate(payload,claude_home(),os.environ.get('CLAUDE_CODE_ENTRYPOINT'))
    except Exception:
        # Emit only a fixed message; never echo private prompts, paths, tool results or secrets.
        event=payload.get('hook_event_name','UserPromptSubmit') if isinstance(payload,dict) else 'UserPromptSubmit'
        result=blocked(event,'上下文护栏检查失败，已暂停；请检查护栏配置，或在 /hooks 中暂时关闭后恢复。')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':main()
