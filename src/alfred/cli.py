"""Command line entry point: `alfred <command>`."""

from __future__ import annotations

import argparse
import re
import sys
import threading
import time
from pathlib import Path

from .config import load_config


def _console():
    try:
        from rich.console import Console
        return Console()
    except ImportError:  # pragma: no cover
        return None


def _out(text: str, style: str | None = None) -> None:
    c = _console()
    if c:
        c.print(text, style=style, highlight=False, markup=False)
    else:
        print(text)


def _make_alfred(args):
    from .assistant import Alfred
    cfg = load_config(args.config)
    alfred = Alfred(cfg)
    if getattr(args, "brain", None):
        ok, msg = alfred.brains.switch(args.brain)
        _out(msg, None if ok else "red")
    return cfg, alfred


def _print_reply(turn) -> str:
    sys.stdout.write("alfred> ")
    parts = []
    for chunk in turn.reply:
        parts.append(chunk)
        sys.stdout.write(chunk)
        sys.stdout.flush()
    sys.stdout.write("\n")
    return "".join(parts)


def cmd_chat(args) -> None:
    from .brain import BrainError
    cfg, alfred = _make_alfred(args)
    _out(f"Alfred (text mode). Brain: {alfred.brains.active}. "
         "Commands: /brain <name>, /brains, /recall <q>, /forget <minutes>, /quit", "dim")
    while True:
        try:
            text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        if text in ("/quit", "/exit"):
            break
        if text.startswith("/brain "):
            _out(alfred.brains.switch(text.split(None, 1)[1].strip())[1])
            continue
        if text == "/brains":
            _show_brains(alfred.brains)
            continue
        if text.startswith("/recall "):
            _show_recall(alfred, text.split(None, 1)[1])
            continue
        if m := re.match(r"/forget (\d+)", text):
            _out(str(alfred.store.forget_since(time.time() - int(m.group(1)) * 60)))
            continue
        try:
            _print_reply(alfred.respond(text))
        except BrainError as e:
            _out(f"[brain error] {e}", "red")


def cmd_ask(args) -> None:
    _, alfred = _make_alfred(args)
    _print_reply(alfred.respond(" ".join(args.question)))


def _show_recall(alfred, question: str) -> None:
    from .memory import plan
    q = plan(question)
    span = (f"{time.strftime('%d %b %H:%M', time.localtime(q.t0))} to "
            f"{time.strftime('%d %b %H:%M', time.localtime(q.t1))}") if q.has_time else "any time"
    _out(f"plan: time={span} slots={q.slots or '-'} visual={q.visual}", "dim")
    hits = alfred.retriever.search(question)
    if not hits:
        _out("(no memories found)")
    for e in hits:
        when = time.strftime("%a %d %b %H:%M", time.localtime(e.ts))
        _out(f"  {e.score:.3f}  [{when}] {e.kind}: {e.text}" + (f"  <{e.ref}>" if e.ref else ""))


def cmd_recall(args) -> None:
    _, alfred = _make_alfred(args)
    _show_recall(alfred, " ".join(args.question))


def _show_brains(mgr) -> None:
    for name, ok, why in mgr.status():
        mark = "*" if name == mgr.active else " "
        _out(f" {mark} {name:<13} {'ready' if ok else 'unavailable'}  {'' if ok else why}",
             None if ok else "dim")


def cmd_brains(args) -> None:
    from .brain import BrainManager
    _show_brains(BrainManager(load_config(args.config)))


def cmd_devices(args) -> None:
    import sounddevice as sd
    print(sd.query_devices())


def cmd_stats(args) -> None:
    from .memory import MemoryStore
    cfg = load_config(args.config)
    for k, v in MemoryStore(cfg.data_dir / "memory.db", cfg.data_dir).stats().items():
        print(f"{k:<12} {v}")


def cmd_backup(args) -> None:
    from .memory.backup import list_snapshots, snapshot
    cfg = load_config(args.config)
    dd = cfg.data_dir
    if not args.list:
        out = snapshot(dd / "memory.db", dd / "backups", tag=args.tag or "manual")
        print(f"saved {out} ({out.stat().st_size / 1e6:.1f} MB, integrity ok)")
    for p, mb in list_snapshots(dd / "backups")[:20]:
        print(f"{p.name:48} {mb:8.1f} MB")


def cmd_memory(args) -> None:
    from .assistant import Alfred
    from .memory.semantic import build_semantic
    cfg = load_config(args.config)
    alfred = Alfred(cfg)
    idx = build_semantic(alfred, cfg)
    if args.action == "drop":
        print(f"deleted {idx.drop(args.model)} vectors made by {args.model} (text kept)")
    elif args.action == "reembed":
        print(f"cleared {idx.reembed(args.model)} vectors; rebuilding...")
        while idx.step(batch=100):
            pass
    elif args.action == "index":
        n = 0
        while (d := idx.step(batch=100)):
            n += sum(d.values())
        print(f"embedded {n} items")
    for name, s in idx.stats()["models"].items():
        print(f"{name:28} {s['vectors']:>7} vectors   {s['missing'] if s['missing'] is not None else '-':>6} waiting")


def cmd_usage(args) -> None:
    from .usage import UsageLog, day_start, month_start, projected_month
    cfg = load_config(args.config)
    log = UsageLog(cfg.data_dir / "memory.db", cfg)
    month = log.totals(month_start())
    today = log.totals(day_start())
    print(f"{'provider':<10} {'plan':<12} {'calls today':>11} {'calls month':>11} "
          f"{'tokens month':>13} {'billed month':>13} {'at paid rates':>14} {'projected':>10}")
    for p, m in sorted(month.items()):
        plan = log.plan(p)["tier"]
        print(f"{p:<10} {plan:<12} {today.get(p, {}).get('calls', 0):>11} {m['calls']:>11} "
              f"{m['tokens'] or 0:>13} {m['billed'] or 0:>13.4f} {m['cost'] or 0:>14.4f} "
              f"{projected_month(m['billed'] or 0):>10.4f}")


def cmd_app(args) -> None:
    from .app.main import main as app_main
    app_main(native=not args.browser, port=args.port, minimized=args.minimized)


def cmd_live(args) -> None:
    import asyncio

    from .live.gemini import GeminiLive
    cfg, alfred = _make_alfred(args)
    try:
        live = GeminiLive(alfred, camera=args.camera, out=lambda s: _out(s))
    except (RuntimeError, ImportError) as e:
        _out(f"can't start live mode: {e}", "red")
        return
    try:
        asyncio.run(live.run())
    except KeyboardInterrupt:
        _out("bye", "dim")


def cmd_setup_kannada(args) -> None:
    from .speech.stt import KANNADA_HF_MODEL, download_kannada_model
    cfg = load_config(args.config)
    name = cfg.get("voice.kannada_stt_model", KANNADA_HF_MODEL)
    _out(f"Downloading {name} (one time, ~3 GB)...", "dim")
    download_kannada_model(name)
    _out("Done. `alfred voice` will use it for Kannada.")


def _start_camera(cfg, store):
    from .vision.camera import Camera
    cam = Camera(store, cfg, on_keyframe=lambda fid, p: None)
    threading.Thread(target=cam.run, daemon=True, name="camera").start()
    return cam


def cmd_capture(args) -> None:
    from .memory import MemoryStore
    cfg = load_config(args.config)
    store = MemoryStore(cfg.data_dir / "memory.db", cfg.data_dir)
    from .vision.camera import Camera
    cam = Camera(store, cfg, on_keyframe=lambda fid, p: _out(f"keyframe {fid}: {p.name}", "dim"))
    _out("Capturing keyframes. Ctrl+C to stop.")
    try:
        cam.run()
    except KeyboardInterrupt:
        cam.stop()


def cmd_caption(args) -> None:
    from .memory import MemoryStore
    from .vision.caption import OllamaCaptioner, caption_pending
    cfg = load_config(args.config)
    store = MemoryStore(cfg.data_dir / "memory.db", cfg.data_dir)
    cap = OllamaCaptioner(cfg.get("vision.caption_model", "qwen3-vl:4b-instruct"),
                          cfg.get("brain.ollama.base_url", "http://localhost:11434"))
    n = caption_pending(store, cfg.data_dir, cap, limit=args.limit)
    _out(f"captioned {n} frames")


def _has_wake_word(text: str, words: list[str]) -> bool:
    low = text.lower()
    return any(w.lower() in low for w in words)


def cmd_voice(args) -> None:
    from .brain import BrainError
    from .speech.mic import Microphone, save_audio
    from .speech.stt import WhisperSTT
    from .speech.tts import build_speaker, sentences

    cfg, alfred = _make_alfred(args)
    v = cfg.section("voice")
    _out("Loading speech models (first run downloads them)...", "dim")
    kn_model = v.get("kannada_stt_model", "BuzzASR/kannada") or None
    try:
        import transformers  # noqa: F401  (the `kannada` extra)
    except ImportError:
        kn_model = None
    stt = WhisperSTT(v.get("stt_model", "large-v3-turbo"), v.get("stt_device", "auto"),
                     v.get("stt_compute_type", "auto"), v.get("languages", ["kn", "en"]),
                     kannada_model=kn_model, english_min_prob=v.get("english_min_prob", 0.6))
    if stt.kannada is not None:
        _out(f"STT on {stt.device} (English: Whisper, Kannada: {kn_model}).", "dim")
    else:
        _out(f"STT on {stt.device}. Kannada speech model off: install the `kannada` extra "
             "for much better Kannada recognition.", "dim")
    speaker = build_speaker(cfg)
    mic = Microphone(v.get("input_device") or None, v.get("vad_aggressiveness", 2),
                     v.get("silence_ms", 600))
    cam = _start_camera(cfg, alfred.store) if args.camera else None

    mode = v.get("mode", "wake")
    wake_words = v.get("wake_words", ["alfred"])
    _out(f"Listening. Brain: {alfred.brains.active}. Mode: {mode}"
         + (" (say 'Alfred ...')" if mode == "wake" else "") + ". Ctrl+C to quit.")
    mic.start()
    try:
        for utt in mic.utterances():
            t0 = time.time()
            tr = stt.transcribe(utt.audio)
            if not tr.text:
                continue
            _out(f"you ({tr.lang}, {time.time() - t0:.2f}s)> {tr.text}")
            audio_ref = None
            if v.get("save_audio", True) and not alfred.paused:
                day = time.strftime("%Y-%m-%d", time.localtime(utt.ts_start))
                rel = f"audio/{day}/{time.strftime('%H%M%S', time.localtime(utt.ts_start))}"
                saved = Path(save_audio(utt.audio, cfg.data_dir / rel))
                audio_ref = saved.relative_to(cfg.data_dir).as_posix()

            if mode == "wake" and not _has_wake_word(tr.text, wake_words):
                alfred.log(tr.text, "me", utt.ts_start, utt.ts_end, tr.lang, audio_ref)
                continue

            mic.mute()  # half duplex: don't transcribe our own voice
            try:
                turn = alfred.respond(tr.text, speaker_ts=utt.ts_start, lang=tr.lang,
                                      audio_ref=audio_ref)
                sys.stdout.write("alfred> ")
                for sentence in sentences(turn.reply):
                    sys.stdout.write(sentence + " ")
                    sys.stdout.flush()
                    speaker.say(sentence)
                sys.stdout.write("\n")
                if cam:
                    cam.paused = alfred.paused
            except BrainError as e:
                _out(f"[brain error] {e}", "red")
            finally:
                mic.unmute()
    except KeyboardInterrupt:
        pass
    finally:
        mic.stop()
        if cam:
            cam.stop()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="alfred", description="Alfred, your local butler")
    p.add_argument("--config", help="path to config.toml (default ./config.toml)")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("chat", help="text conversation (no mic needed)")
    s.add_argument("--brain")
    s.set_defaults(fn=cmd_chat)

    s = sub.add_parser("voice", help="voice conversation through mic and speakers")
    s.add_argument("--brain")
    s.add_argument("--camera", action="store_true", help="also capture webcam keyframes")
    s.set_defaults(fn=cmd_voice)

    s = sub.add_parser("ask", help="one question, one answer")
    s.add_argument("question", nargs="+")
    s.add_argument("--brain")
    s.set_defaults(fn=cmd_ask)

    s = sub.add_parser("recall", help="show what memory retrieval finds (no brain call)")
    s.add_argument("question", nargs="+")
    s.set_defaults(fn=cmd_recall)

    sub.add_parser("capture", help="webcam keyframe capture only").set_defaults(fn=cmd_capture)
    s = sub.add_parser("caption", help="caption stored keyframes with the Ollama vision model")
    s.add_argument("--limit", type=int, default=50)
    s.set_defaults(fn=cmd_caption)
    sub.add_parser("brains", help="list brains and whether each is ready").set_defaults(fn=cmd_brains)
    sub.add_parser("devices", help="list audio devices").set_defaults(fn=cmd_devices)
    sub.add_parser("stats", help="memory row counts").set_defaults(fn=cmd_stats)
    s = sub.add_parser("backup", help="snapshot memory.db now (or --list snapshots)")
    s.add_argument("--list", action="store_true")
    s.add_argument("--tag", default="", help="label, e.g. before-migration")
    s.set_defaults(fn=cmd_backup)
    s = sub.add_parser("memory", help="memory index per embedding model: status, index, reembed, drop")
    s.add_argument("action", nargs="?", default="status", choices=["status", "index", "reembed", "drop"])
    s.add_argument("model", nargs="?", default="", help="e.g. e5-small@384 or gemini-embedding-2@768")
    s.set_defaults(fn=cmd_memory)
    s = sub.add_parser("usage", help="model calls, tokens and cost per provider")
    s.set_defaults(fn=cmd_usage)
    s = sub.add_parser("app", help="open the Alfred desktop app")
    s.add_argument("--browser", action="store_true", help="open in the web browser instead")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--minimized", action="store_true", help="start minimised (used at login)")
    s.set_defaults(fn=cmd_app)
    s = sub.add_parser("live", help="real-time voice (and camera) through Gemini Live; "
                                    "audio/video go to Google")
    s.add_argument("--camera", action="store_true", help="also stream the webcam (1 frame/s)")
    s.set_defaults(fn=cmd_live)
    sub.add_parser("setup-kannada", help="download and convert the Kannada speech model (~3 GB)"
                   ).set_defaults(fn=cmd_setup_kannada)

    args = p.parse_args(argv)
    if sys.platform == "win32":  # Kannada in the Windows console
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if args.cmd is None:  # plain `alfred` opens the desktop app
        args = p.parse_args(["app"] + (argv or []))
    args.fn(args)


if __name__ == "__main__":
    main()
