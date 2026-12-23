"""用法：python scenarios.py。只在临时目录里模拟，不碰真实会话。"""
import json,sys,tempfile,importlib.util
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8')
s=importlib.util.spec_from_file_location('g',Path(__file__).with_name('context_guard.py'));g=importlib.util.module_from_spec(s);s.loader.exec_module(g)
temp=tempfile.TemporaryDirectory();home=Path(temp.name);g.EXCLUDED_DIRS=(str(home/'bot'),);n=0;ok=True
class S:
    def __init__(s,name,entry):
        s.f=home/'projects'/'p'/(name+'.jsonl');s.f.parent.mkdir(parents=True,exist_ok=True);s.e=entry;s.i=0;s.text=''
    def use(s,size):
        s.i+=1
        with s.f.open('a',encoding='utf-8') as o:o.write(json.dumps({'type':'assistant','entrypoint':s.e,'message':{'id':f'm{s.i}','usage':{'input_tokens':2,'cache_read_input_tokens':size-2,'output_tokens':0}}})+'\n')
    def compact(s):
        with s.f.open('a',encoding='utf-8') as o:o.write(json.dumps({'type':'system','subtype':'compact_boundary'})+'\n')
    def ev(s,event,prompt='继续',cwd='project'):
        r=g.evaluate({'hook_event_name':event,'cwd':cwd,'transcript_path':str(s.f),'prompt':prompt,'tool_calls':[]},home,s.e)
        s.text=r.get('systemMessage') or r.get('reason') or ''
        if r.get('decision')=='block' or r.get('continue') is False:return '结束'
        return '预警' if r.get('systemMessage') else '放行'
def eq(label,got,want):
    global ok,n;n+=1;good=got==want;ok&=good;print('通过' if good else '失败',label,'→',got,'' if good else f'应为 {want}')
U,B='UserPromptSubmit','PostToolBatch'
for e,warn,hard in (('claude-desktop',250_000,350_000),('claude-vscode',150_000,250_000)):
    w,h=warn//10_000,hard//10_000
    a=S('a'+e,e);eq(f'{e} 新对话第一句(记录文件还没生成)',a.ev(U),'放行')
    a.use(warn-1000);eq(f'差一点到 {w} 万',a.ev(B),'放行')
    a.use(warn+1000);eq(f'刚过 {w} 万',a.ev(B),'预警')
    eq('提醒文字里的数字',(f'“已到 {w} 万' in a.text,f'{warn:,} 提醒线' in a.text,f'{hard:,} 将暂停' in a.text),(True,True,True))
    a.use(warn+10_000);eq('不重复提醒',a.ev(B),'放行')
    a.use(hard-1000);eq(f'差一点到 {h} 万',a.ev(B),'放行')
    a.use(hard+1000);eq(f'刚过 {h} 万，工作途中',a.ev(B),'结束');eq('结束后再发消息',a.ev(U),'结束');eq('结束后发 /compact',a.ev(U,'/compact'),'放行')
    a.compact();a.use(40_000);eq('压缩后',a.ev(U),'放行');a.use(warn+2000);eq('压缩后再过提醒线',a.ev(B),'预警')
b=S('b','claude-desktop');b.use(400_000);eq('安装时正在进行的回合不切断',b.ev(B),'放行');eq('它的下一条消息',b.ev(U),'结束')
c=S('c','sdk-cli');c.use(400_000);eq('命令行后台程序不管',c.ev(U)+c.ev(B),'放行放行')
d=S('d','claude-desktop');d.use(400_000);eq('排除的文件夹不管',d.ev(U,cwd=str(home/'bot'/'x')),'放行')
m=S('m','claude-vscode');m.use(200_000);eq('VS Code 里 20 万',m.ev(U),'预警')
m.e='claude-desktop';eq('同一对话换到桌面，按桌面的线',m.ev(U),'放行')
m.e='claude-vscode';eq('再换回 VS Code，按 VS Code 的线',m.ev(U),'预警')
print(f'{n} 项，'+('全部通过' if ok else '有失败'));temp.cleanup();sys.exit(0 if ok else 1)
