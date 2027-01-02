"""The recorder's command, run by `tools/recorded.sh` inside the sandbox: see there."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCENE_SECONDS = 420
FIRST = ('every_other_tool',)  # it takes as long as three others, so nothing waits for it at the end


def scene(name, out):
    """Play one scene, in this process alone, and write what came of it to a file of its own."""
    import scenes
    began = time.monotonic()
    made = scenes.SCENES[name]()
    Path(out, f'{name}.part').write_text(json.dumps(made, ensure_ascii=False), 'utf-8')
    Path(out, f'{name}.seconds').write_text(f'{time.monotonic() - began:.1f}')


def lane(out, names):
    """Play the scenes nobody has taken yet, one after the other, each in a process of its own."""
    failed = 0
    for name in sorted(names, key=lambda name: name not in FIRST):
        try:
            os.close(os.open(Path(out, f'{name}.taken'), os.O_CREAT | os.O_EXCL))
        except FileExistsError:
            continue
        with open(Path(out, f'{name}.said'), 'w+', encoding='utf-8') as said:
            try:
                code = subprocess.run([sys.executable, str(HERE / 'recorded.py'), 'scene', name, out], stdout=said, stderr=said,
                                      timeout=SCENE_SECONDS).returncode
            except subprocess.TimeoutExpired:
                code = f'no end after {SCENE_SECONDS} s'
            if code:
                failed += 1
                said.seek(0)
                print(f'The scene {name} failed ({code}):\n{said.read()[-6000:]}', flush=True)
    return failed


def gathered(out, names, to):
    """Put the scenes' parts together as one recording in the folder `to`."""
    import keeping
    missing = [name for name in names if not Path(out, f'{name}.part').exists()]
    if missing:
        print(f'NOT RECORDED: {", ".join(missing)}')
        return 1
    parts = {name: Path(out, f'{name}.part').read_text('utf-8') for name in names}
    here = [name for name, part in parts.items() if str(HERE.parents[1]) in part]
    if here:  # it is to be the same wherever the tree stands, and it is public
        at = parts[here[0]].index(str(HERE.parents[1]))
        print(f'NOT RECORDED: the path of this tree is in {", ".join(here)}, as: {parts[here[0]][max(0, at - 300):at + 300]}')
        return 1
    keeping.write(to, {name: json.loads(part) for name, part in parts.items()})
    size = sum(path.stat().st_size for path in Path(to).glob('*.json'))
    seconds = ', '.join(f'{name} {Path(out, f"{name}.seconds").read_text()}' for name in names)
    print(f'{len(names)} scenes recorded, {size:,} bytes. Seconds of each: {seconds}')
    return 0


def main(what, *given):
    sys.path.insert(0, str(HERE))
    if what == 'folder':
        import folder
        return folder.main()
    if what == 'scene':
        return scene(*given)
    if what == 'compare':
        import comparing
        return comparing.main(*given)
    out, *names = given[:1] if what == 'lane' else given[:2]
    import scenes
    chosen = given[2 if what == 'gather' else 1:] or tuple(scenes.SCENES)
    unknown = [name for name in chosen if name not in scenes.SCENES]
    if unknown:
        print(f'No scene is named {", ".join(unknown)}. They are: {", ".join(scenes.SCENES)}')
        return 2
    return lane(out, chosen) if what == 'lane' else gathered(out, chosen, names[0])


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
