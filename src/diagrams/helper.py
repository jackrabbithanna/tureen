"""The process that draws: Mermaid in JavaScriptCore, one diagram at a time (`renderer` starts it, and says when it ends).

    python3 helper.py MERMAID SECONDS

MERMAID is Mermaid's own file. A script, run by its path: it imports nothing of Tureen's, and of others only `gi`.

Its first line of output is `{"ready": true}`, or `{"unavailable": "why"}`, after which it ends. Then, for each line of
JSON on its input, `{"source", "config", "now", "check"}`, one line of JSON on its output: `{"type", "width", "height",
"svg"}`, with `text` where the type has a text form and `check` is false, or `{"error": {"code", "message", "line",
"column"}, "type"}`. Nothing else is written there: what anything in this process prints goes to /dev/null.

It ends at the end of its input, so with whoever started it. JavaScriptCore cannot be interrupted from inside, so a
drawing that never returns is bounded by the kernel: an alarm of SECONDS, whose signal ends this process and no other."""
import json
import os
import signal
import sys

DRAW = r'''
var tureenReply = null;
function tureenDraw(line) {
  tureenReply = null;
  const asked = JSON.parse(line), options = {config: asked.config, now: asked.now};
  const wrong = fault => {
    const error = {code: String(fault && fault.code || 'INTERNAL'),
                   message: String(fault && (fault.shortMessage || fault.message) || fault)};
    for (const place of ['line', 'column']) if (Number.isInteger(fault && fault[place])) error[place] = fault[place];
    const reply = {error};
    try { reply.type = mermaid.detectType(asked.source); } catch (_) {}
    tureenReply = JSON.stringify(reply);
  };
  mermaid.render('d', asked.source, options).then(drawn => {
    const made = {type: drawn.diagramType, width: drawn.width, height: drawn.height, svg: drawn.svg};
    const done = () => { tureenReply = JSON.stringify(made); };
    if (asked.check || !mermaid.supportsFormat(drawn.diagramType, 'ascii')) return done();
    return mermaid.render('d', asked.source, {...options, format: 'ascii'}).then(
      written => { made.text = written.text; done(); }, done);
  }).catch(wrong);
}
'''


def own_output() -> int:
    """The output replies are written to, as a descriptor of its own; standard output and error go nowhere from here on."""
    replies = os.dup(1)
    nowhere = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nowhere, 1)
    os.dup2(nowhere, 2)
    os.close(nowhere)
    return replies


def write(replies: int, line: str) -> None:
    left = memoryview(line.encode('utf-8', 'replace') + b'\n')
    while left:
        left = left[os.write(replies, left):]


def load(path: str):
    """`draw(line)`, the reply to a line as a line, with Mermaid loaded; raises where it cannot be."""
    import gi
    gi.require_version('JavaScriptCore', '6.0')
    from gi.repository import JavaScriptCore
    context = JavaScriptCore.Context()

    def evaluate(code: str):
        value = context.evaluate(code, -1)
        fault = context.get_exception()
        if fault is not None:
            context.clear_exception()
            raise RuntimeError(fault.get_message())
        return value

    with open(path, encoding='utf-8') as file:
        evaluate(file.read())
    evaluate(DRAW)

    def draw(line: str) -> str:
        # JSON in ASCII, since a C string ends at a NUL.
        context.set_value('tureenLine', JavaScriptCore.Value.new_string(context, line))
        try:
            evaluate('tureenDraw(tureenLine)')
            # Its promises are settled when `evaluate` returns: Mermaid waits for no timer and reads no file here.
            reply = evaluate('tureenReply')
            if reply.is_string():
                return reply.to_string()
            fault = 'The drawing did not finish.'
        except RuntimeError as error:
            fault = str(error)
        return json.dumps({'error': {'code': 'INTERNAL', 'message': fault}})
    return draw


def main(argv) -> int:
    replies = own_output()
    seconds = int(argv[1])
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})
    signal.alarm(seconds)
    try:
        draw = load(argv[0])
    except Exception as error:
        write(replies, json.dumps({'unavailable': str(error) or type(error).__name__}))
        return 0
    write(replies, json.dumps({'ready': True}))
    while True:
        signal.alarm(0)
        line = sys.stdin.buffer.readline()
        if not line.endswith(b'\n'):
            return 0
        signal.alarm(seconds)
        write(replies, draw(line.decode('ascii')))


if __name__ == '__main__':
    main(sys.argv[1:])
    os._exit(0)  # nothing to tidy, and JavaScriptCore's own end takes a while
