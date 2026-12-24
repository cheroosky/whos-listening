# Who's Listening

A history of which apps used your microphone, camera or screen on Linux.

```
Microphone      vesktop  (from Headset)
Screen          obs  (from kwin)
```

## Use

You need Python 3.10 or newer and PipeWire, which most current Linux desktops use.

```bash
./whos_listening.py            # what is being used right now
./whos_listening.py on         # keep a history, now and at every login
./whos_listening.py history    # the last 7 days
./whos_listening.py off        # stop, but keep the history
```

While it is on, you get a notification the first time an app uses your microphone, camera or screen.

"Computer sound" means an app is recording what you hear, not your microphone.

## Good to know

- It notes that an app was listening, never what was said or shown.
- It sees apps that go through PipeWire, and apps you run that open a webcam directly. It can miss programs that use
  the sound card directly, screenshots, and older X11 apps that read the screen.
- Apps choose their own names, so it can't stop malware that is trying to hide.
- The history stays in `~/.local/state/whos-listening`, readable only by you.

## License

MIT. See [LICENSE](LICENSE).
