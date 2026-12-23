"""安装或卸载守卫：只增删自己的三条钩子，其他设置原样保留，改之前先备份。

python install.py            安装
python install.py --remove   卸载
"""
import json
import shutil
import sys
import uuid
from pathlib import Path

from context_guard import claude_home

EVENTS = ('UserPromptSubmit', 'PostToolBatch', 'PostCompact')


def is_guard(hook):
    return any(Path(str(arg)).name == 'context_guard.py' for arg in hook.get('args') or [])


def without_guard(config):
    """返回去掉守卫钩子之后的设置。"""
    config = json.loads(json.dumps(config))
    hooks = config.get('hooks', {})
    for event in EVENTS:
        if event not in hooks:
            continue
        entries = []
        for entry in hooks[event]:
            kept = [hook for hook in entry.get('hooks', []) if not is_guard(hook)]
            if kept:
                entries.append({**entry, 'hooks': kept})
        if entries:
            hooks[event] = entries
        else:
            del hooks[event]
    if 'hooks' in config and not hooks:
        del config['hooks']
    return config


def with_guard(config, script):
    config = without_guard(config)
    for event in EVENTS:
        config.setdefault('hooks', {}).setdefault(event, []).append({'hooks': [{
            'type': 'command',
            'command': sys.executable,
            'args': ['-X', 'utf8', str(script)],
            'timeout': 15,
            # 守卫自己出错时宁可停下，也不假装还在保护；压缩之后那一步除外，免得卡住恢复。
            'onFailure': 'continue' if event == 'PostCompact' else 'block',
            'statusMessage': '检查对话长度',
        }]})
    return config


def main():
    home = claude_home()
    settings = home / 'settings.json'
    script = home / 'hooks' / 'context_guard.py'
    remove = '--remove' in sys.argv[1:]

    original = settings.read_bytes() if settings.exists() else None
    config = json.loads(original.decode('utf-8-sig')) if original else {}
    if not remove and config.get('disableAllHooks'):
        sys.exit('设置里关掉了所有钩子（disableAllHooks），装了也不会生效，没有改动。')

    if original:
        backup = settings.with_name('settings.json.before-context-guard-' + uuid.uuid4().hex[:8])
        shutil.copy2(settings, backup)
        print('原设置已备份：', backup)
    if not remove:
        script.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(Path(__file__).with_name('context_guard.py'), script)

    result = without_guard(config) if remove else with_guard(config, script)
    temporary = settings.with_name('settings.' + uuid.uuid4().hex + '.tmp')
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if (settings.read_bytes() if settings.exists() else None) != original:
        temporary.unlink()
        sys.exit('准备期间设置被别的程序改过，没有覆盖，请重新运行。')
    temporary.replace(settings)
    print('已卸载，其他设置没动。' if remove else '已安装，重新打开编辑器或桌面应用后生效。')


if __name__ == '__main__':
    main()
