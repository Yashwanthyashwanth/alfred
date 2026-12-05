# Display window, volume and brightness

A separate window Alfred opens and controls to show photos, news, websites and YouTube; it can also
change the laptop's volume and brightness.

| Action | Voice |
| --- | --- |
| Photos | "Show my photos", "show photos of mom", "show 204554.jpg" |
| News | "Show me news about Bengaluru" |
| Web | "Search the web for…", "open bbc.com", "open the OneIndia link" |
| YouTube | "Play lofi music on YouTube", "pause", "mute", "skip forward" |
| Scroll | "Scroll down", "go to the top" |
| Window | "Full screen", "half the screen", "left half", "smaller", "minimise", "close it" |
| Laptop | "Volume to 40", "mute", "brightness 60" |

How it works: `display/window.py` runs in its own process (pywebview / Edge WebView2) with a
token-protected local control server; `display/client.py` drives it. Files are served only from
Alfred's folders and shared folders, never secrets. News comes from Google News' RSS feed laid out as
a page; web search uses DuckDuckGo (Google robot-checks embedded windows). Misheard file names match
the closest one and Alfred asks; a number in a photo request ("show 204.554") opens that file. Asking
for the same pictures again within 5 minutes shows different ones, and says so when there are no more. Volume uses pycaw; brightness uses screen-brightness-control
(minimum 5%, laptop screen only).
