"""Protected windows (.env, blocked titles) are blacked out where they really show, not by their whole rectangle.
A ".env - Visual Studio Code" window hidden behind others used to black out 1,149 of 1,200 rows of every screenshot."""

import numpy as np

from alfred.app import screen as sc
from alfred.app.screen import CELL, ScreenShare, Window, visible_cells

SCREEN = (0, 0, 1920, 1200)


def stack(*windows):
    """root_at(x, y) for windows given top-first as (hwnd, (l, t, r, b)): the first one containing the point is what you see."""
    def root_at(x, y):
        for hwnd, (l, t, r, b) in windows:
            if l <= x < r and t <= y < b:
                return hwnd
        return 0
    return root_at


def covered(cells, x, y):
    return (x // CELL, y // CELL) in cells


def test_a_protected_window_hidden_behind_others_blacks_out_nothing():
    secret = (-9, -9, 1929, 1149)                                   # maximised, like the VS Code window in the bug
    root_at = stack((1, (-9, -9, 1929, 1149)), (2, secret))         # another maximised window is in front of it
    assert visible_cells(2, secret, SCREEN, root_at) == set()


def test_a_visible_protected_window_is_blacked_out_all_the_way_across_with_a_margin():
    rect = (400, 300, 1000, 700)
    cells = visible_cells(7, rect, SCREEN, stack((7, rect), (1, (0, 0, 1920, 1200))))
    assert all(covered(cells, x, y) for x in range(400, 1000, 3) for y in range(300, 700, 3))      # every pixel of it
    assert covered(cells, 390, 500) and covered(cells, 1005, 500)                                  # plus one cell of margin
    assert not covered(cells, 300, 500) and not covered(cells, 1100, 500) and not covered(cells, 700, 200)   # and no more


def test_a_half_covered_window_is_blacked_out_only_where_it_shows():
    rect = (400, 300, 1400, 800)
    cells = visible_cells(7, rect, SCREEN, stack((9, (900, 0, 1920, 1200)), (7, rect)))           # something covers its right part
    assert all(covered(cells, x, y) for x in range(400, 900, 3) for y in range(300, 800, 3))      # the part that shows
    assert not covered(cells, 1100, 500) and not covered(cells, 1300, 700)                         # the covered part is left alone
    assert not any(cx * CELL > 900 + 2 * CELL for cx, _ in cells)


def test_a_thin_visible_strip_along_an_edge_is_found():
    rect = (400, 300, 1400, 800)
    cells = visible_cells(7, rect, SCREEN, stack((9, (406, 0, 1920, 1200)), (7, rect)))           # only 6 px of it shows
    assert all(covered(cells, x, y) for x in range(400, 406) for y in range(300, 800))
    cells = visible_cells(7, rect, SCREEN, stack((9, (0, 0, 1920, 794)), (7, rect)))              # a strip along the bottom
    assert all(covered(cells, x, y) for x in range(400, 1400, 5) for y in range(794, 800))


def test_the_part_off_the_screen_is_ignored_and_a_tiny_window_is_handled():
    cells = visible_cells(7, (-300, -300, 200, 200), SCREEN, stack((7, (-300, -300, 200, 200))))
    assert covered(cells, 0, 0) and covered(cells, 150, 150) and all(cx >= -1 and cy >= -1 for cx, cy in cells)
    assert visible_cells(7, (100, 100, 101, 101), SCREEN, stack((7, (100, 100, 101, 101)))) == set()


# ---- through ScreenShare: the picture itself ---------------------------------------------------------------------

def share_with(monkeypatch, windows, blocked_hwnds, root_at):
    share = ScreenShare.__new__(ScreenShare)
    share.extra_blocked, share.cache_s, share._cells = (lambda title: False), 0.0, {}
    wins = [Window(h, "secrets.env" if h in blocked_hwnds else "ordinary", rect) for h, rect in windows]
    monkeypatch.setattr(sc, "list_windows", lambda exclude_titles=(): wins)
    monkeypatch.setattr(sc, "_root_owner_at", root_at)
    monkeypatch.setattr(sc, "visible_cells", lambda hwnd, rect, bounds, root_at=root_at, cell=CELL: visible_cells(hwnd, rect, bounds, root_at, cell))
    return share


def test_a_hidden_secret_window_leaves_the_picture_whole_and_a_shown_one_is_hidden(monkeypatch):
    img = np.full((1200, 1920, 3), 200, np.uint8)
    secret = (-9, -9, 1929, 1149)
    hidden = share_with(monkeypatch, [(1, secret), (2, secret)], {2}, stack((1, secret), (2, secret)))
    hidden._black_out_env_windows(img, 0, 0)
    assert int(img.min()) == 200                                                               # nothing blacked at all: no band
    box, full = (500, 300, 900, 600), (0, 0, 1920, 1200)
    shown = share_with(monkeypatch, [(2, box), (1, full)], {2}, stack((2, box), (1, full)))
    shown._black_out_env_windows(img, 0, 0)
    assert img[300:600, 500:900].max() == 0 and img[100, 100, 0] == 200 and img[1000, 1500, 0] == 200


def test_the_picture_is_hidden_correctly_when_only_part_of_the_screen_is_captured(monkeypatch):
    img = np.full((400, 600, 3), 200, np.uint8)                                                # a window shared at (1000, 500)
    rect = (1100, 600, 1300, 800)
    share = share_with(monkeypatch, [(5, rect)], {5}, stack((5, rect)))
    share._black_out_env_windows(img, 1000, 500)
    assert img[100:300, 100:300].max() == 0 and img[10, 10, 0] == 200 and img[380, 580, 0] == 200


def test_the_visible_cells_can_be_reused_briefly_while_recording_but_not_for_screenshots(monkeypatch):
    calls = []
    rect = (500, 300, 900, 600)

    def root_at(x, y):
        calls.append(1)
        return 5 if rect[0] <= x < rect[2] and rect[1] <= y < rect[3] else 0
    share = share_with(monkeypatch, [(5, rect)], {5}, root_at)
    img = np.full((1200, 1920, 3), 200, np.uint8)
    share.cache_s = 0.25
    share._black_out_env_windows(img, 0, 0)
    first = len(calls)
    share._black_out_env_windows(img, 0, 0)
    assert len(calls) == first                                                                   # reused: recording is not slowed
    share.cache_s = 0.0
    share._black_out_env_windows(img, 0, 0)
    assert len(calls) > first                                                                    # a screenshot always looks afresh
    img2 = np.full((1200, 1920, 3), 200, np.uint8)
    share.cache_s = 0.25
    share._black_out_env_windows(img2, 0, 0)                                                     # the window moved: look again
    share._cells[5] = (share._cells[5][0], (0, 0, 10, 10), share._cells[5][2], share._cells[5][3])
    n = len(calls)
    share._black_out_env_windows(img2, 0, 0)
    assert len(calls) > n


def test_the_recording_source_uses_the_short_cache(monkeypatch):
    import alfred.vision.media as media
    made = []
    monkeypatch.setattr("alfred.app.screen.ScreenShare.__init__", lambda self, *a, **k: made.append(self) or None)
    monkeypatch.setattr("alfred.app.screen.ScreenShare.frame", lambda self: None)
    media.screen_frame_source()
    assert made and made[0].cache_s == 0.25
