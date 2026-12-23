"""演示：模拟一段越来越长的对话，让守卫逐次检查，再把它的判断画成图。只在临时文件夹里跑，不碰真实对话。

python demo.py         只看文字结果
python demo.py --svg   同时更新 docs/demo.svg
"""
import json
import sys
import tempfile
from pathlib import Path

import context_guard as guard

# 每次请求后的对话长度，单位千词元，是编的；压缩前一段，压缩后一段。
BEFORE = [45, 58, 66, 81, 92, 110, 124, 137, 153, 168, 179, 196, 211, 228, 241, 256]
AFTER = [48, 63, 75, 92, 104, 121]


def judge(result):
    if result.get('decision') == 'block' or result.get('continue') is False:
        return '暂停', result.get('reason') or result['stopReason']
    return ('提醒', result['systemMessage']) if 'systemMessage' in result else ('放行', '')


def simulate():
    """返回每一步的（说明，长度，判断，守卫给出的原话）。"""
    steps = []
    with tempfile.TemporaryDirectory() as temp:
        home = Path(temp)
        transcript = home / 'projects' / 'demo' / 'one.jsonl'
        transcript.parent.mkdir(parents=True)

        def append(row):
            with transcript.open('a', encoding='utf-8') as output:
                output.write(json.dumps(row) + '\n')

        def check(event, **extra):
            payload = {'hook_event_name': event, 'transcript_path': str(transcript), **extra}
            return judge(guard.evaluate(payload, home, 'claude-vscode'))

        def request(thousands):
            append({'type': 'assistant', 'message': {'id': str(len(steps)), 'usage': {'input_tokens': thousands * 1000}}})
            steps.append(('请求', thousands, *check('PostToolBatch', tool_calls=[])))

        for thousands in BEFORE:
            request(thousands)
        for text in ('继续', '/compact'):
            steps.append((f'发送“{text}”', BEFORE[-1], *check('UserPromptSubmit', prompt=text)))
        append({'type': 'system', 'subtype': 'compact_boundary'})
        for thousands in AFTER:
            request(thousands)
    return steps


def draw(steps):
    """画折线图。三个标注的位置都从模拟结果里找，不写死。"""
    width, left, right, top, bottom = 760, 64, 640, 92, 352
    warn, hard = (limit / 1000 for limit in guard.LIMITS)
    requests = [step for step in steps if step[0] == '请求']
    x = [left + 14 + (right - left - 28) * i / (len(requests) - 1) for i in range(len(requests))]

    def y(thousands):
        return bottom - (bottom - top) * thousands / 300

    remind = next(i for i, step in enumerate(requests) if step[2] == '提醒')
    stop = next(i for i, step in enumerate(requests) if step[2] == '暂停')
    resume = stop + 1
    assert requests[resume][2] == '放行'
    parts = []

    def text(px, py, content, kind='n', anchor='start'):
        parts.append(f'<text class="{kind}" x="{px:.0f}" y="{py:.0f}" text-anchor="{anchor}">{content}</text>')

    text(24, 34, '一段模拟的对话，守卫每次检查时怎么判断', 't')
    text(24, 58, '长度是编的，判断是真的跑脚本得到的；按 VS Code（代码编辑器）的两条线')
    for thousands in (0, 100, 200, 300):
        parts.append(f'<path class="{"axis" if not thousands else "grid"}" d="M{left} {y(thousands):.1f}H{right}"/>')
        text(left - 8, y(thousands) + 5, f'{thousands // 10} 万' if thousands else '0', anchor='end')
    for limit, name in ((warn, '提醒线'), (hard, '暂停线')):
        parts.append(f'<path class="limit" d="M{left} {y(limit):.1f}H{right}"/>')
        text(right + 8, y(limit) + 5, f'{name} {limit / 10:.0f} 万')
    points = [f'{px:.1f} {y(step[1]):.1f}' for px, step in zip(x, requests)]
    parts.append(f'<path class="line" d="M{"L".join(points[:resume])}"/>')
    parts.append(f'<path class="line" d="M{"L".join(points[resume:])}"/>')
    parts.append(f'<path class="drop" d="M{points[stop]}L{points[resume]}"/>')
    for i, color in ((remind, '#fbb315'), (stop, '#dc3c3d'), (resume, '#0aac23')):
        parts.append(f'<circle cx="{x[i]:.1f}" cy="{y(requests[i][1]):.1f}" r="7" fill="{color}" stroke="#fff" stroke-width="2"/>')
    text(x[remind] - 14, y(requests[remind][1]) - 12, '① 提醒：先写交接文档', 'b', 'end')
    text(x[stop] - 14, y(requests[stop][1]) - 12, '② 暂停，再发消息也不放行', 'b', 'end')
    text(x[resume] + 4, y(requests[resume][1]) + 28, '③ 压缩后恢复', 'b')
    text((left + right) / 2, bottom + 26, '时间往右走，每个点是一次请求', anchor='middle')
    for px, step in zip(x, requests):
        parts.append(f'<circle cx="{px:.1f}" cy="{bottom}" r="1.5" fill="#666"/>')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} 396" width="{width}" height="396" role="img" aria-label="模拟对话的长度折线图：到 {warn / 10:.0f} 万时提醒，到 {hard / 10:.0f} 万时暂停，压缩后恢复">
<style>
text{{font-family:"Microsoft YaHei","PingFang SC","Noto Sans CJK SC","Noto Sans SC",sans-serif}}
.t{{font-size:18px;font-weight:600;fill:#191919}}.b{{font-size:15px;font-weight:600;fill:#191919}}.n{{font-size:14px;fill:#555}}
.grid{{stroke:#e7e7e7}}.axis{{stroke:#c2c2c2}}.limit{{stroke:#666;stroke-width:1.5;stroke-dasharray:6 4}}
.line,.drop{{fill:none;stroke:#2563eb;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}}.drop{{stroke-dasharray:2 5}}
</style>
<rect x="1" y="1" width="{width - 2}" height="394" rx="14" fill="#fff" stroke="#cbd5e1"/>
''' + '\n'.join(parts) + '\n</svg>\n'


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    result = simulate()
    for name, thousands, verdict, words in result:
        print(f'{name}，长度 {thousands / 10:g} 万 → {verdict}' + (f'\n    {words}' if words else ''))
    if '--svg' in sys.argv[1:]:
        target = Path(__file__).with_name('docs') / 'demo.svg'
        target.parent.mkdir(exist_ok=True)
        target.write_text(draw(result), encoding='utf-8', newline='\n')
        print('已更新', target.name)
