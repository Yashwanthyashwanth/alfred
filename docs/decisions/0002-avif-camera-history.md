# 0002: Keep only meaningful frames, as full-resolution AVIF

Date: 2026-12-05 · Status: accepted

Context: Yashwanth wanted every second processed, unnecessary frames discarded, and kept frames
"near original quality" while saving storage.

Decision: compare each 1/s frame on a 64×36 copy; keep new settled scenes, one per 30 s of activity
and a 10-minute heartbeat; drop the rest in memory. Store AVIF quality 85, speed 8.

Measured on a 720p frame: AVIF 32 KB at PSNR 47.6 dB in ~31 ms; JPEG q95 108 KB at 49.2 dB; raw
2.7 MB. Consequences: ~80× smaller than raw, ~3× smaller than JPEG, visually identical; needs
Pillow ≥ 11.3 (AVIF built in); browsers and WebView2 display it natively.
