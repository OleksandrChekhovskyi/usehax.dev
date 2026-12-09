# usehax.dev

Static landing page for [hax](https://github.com/OleksandrChekhovskyi/hax), served via
GitHub Pages at [usehax.dev](https://usehax.dev).

To preview locally:

```sh
python3 -m http.server 8000
```

then open <http://localhost:8000>. If the browser shows a stale page after an edit,
force-reload (Cmd+Shift+R): `http.server` sends no cache headers, so browsers fall back to
heuristic caching.

## The demo

The hero plays `demo.cast`, a terminal recording replayed by
[asciinema-player](https://github.com/asciinema/asciinema-player) — real terminal state, not
video, so the text stays text. `vendor/` holds the player bundle (v3.17.0), copied from the
project's release assets and committed so the page has no build step and no CDN.

Player and recording together weigh about half a megabyte, so neither is on the critical path:
`demo-poster.png` stands in, and the assets are prefetched at low priority once the page has
finished loading, so a click on play usually has nothing left to fetch. That prefetch is
skipped when the browser reports a metered or slow connection.

`demo.cast` is not the recording as made: that is `takes/demo.cast`, and `tools/retime.py`
derives the published one from it, so the player plays it at its own pace. The model's waits
shrink to a few seconds, with spinner frames dropped so the spinner turns at its usual speed
while hax's elapsed time, which stays the real one, races. A batch of edits taller than the
screen unfolds a line at a time and stops briefly on each finished diff, and each answer is
held long enough to read before the next prompt. The player's own speed and idle limit cannot
do this: they would play diffs as fast as everything else, and clip the holds. The rules and
their numbers are in the script's docstring and constants.

The window frame — title bar, dots, shadow — is CSS in `style.css`; the poster and the player
hold only the terminal itself, stacked in one box with a pinned aspect ratio so that neither
starting playback nor the player's own initial resize moves the page. That box also reserves
34px below the screen for the player's control bar, which is laid out inside the player and
would otherwise be clipped, making hover appear to do nothing.

Left to fit the width it is given, the player solves for a font size and lands on a fraction
of a pixel, which smears glyphs on low-DPI screens. So it is asked for exactly 14px instead,
and `.demo-window` is capped at the width 80 columns occupy at that size (676.25px, plus its 1px
borders). Below that width there is no room for the exact size, and the player falls back to
scaling to fit — see the create call in `demo.js`.

14px is a compromise. Only multiples of 4 stay whole at both 125% and 150% zoom, since 125%
multiplies by 1.25, but 16px makes the demo dwarf the hero's text beside it, and 12px makes it
hard to read. 14px is whole at 100%, 150% and 200%, and 17.5px, slightly soft, at 125%.

Changing it means changing three things in step: `terminalFontSize` and `TERMINAL_WIDTH` in
`demo.js`, `max-width` on `.demo-window` and the hero's grid column and `aspect-ratio` on
`.demo` in `style.css`, and the dimensions near the top of `tools/make-poster.sh` — then
re-running that script.

`demo-card.png` is the Open Graph link preview, built from the same recording. Social cards
want roughly 1.91:1 and a terminal is 1.17:1, so it is composed — wordmark, tagline, and the
screen running off the bottom edge — rather than cropped, and its terminal is set larger
because a card is shown at about half size in a feed. Twitter reads the `og:*` tags, so
`index.html` only sets the card type separately. Its frame is an early one, unlike the
poster's: a preview is met cold, with no page around it to say what this is, so it wants the
banner in shot. `og:image:alt` describes that frame.

`demo.gif` and `demo-still.png` are the odd ones out — the page never loads them. They exist
for external listings, which take a URL rather than embedding a player, and hold the
recording's first turn alone: one question, answered, in 14 seconds. agg draws them in the
page's typeface, so they sit beside the poster and the card without looking like a different
program.

To replace the demo, record at 80x30, retime, and regenerate the images:

```sh
asciinema rec --cols 80 --rows 30 takes/demo.cast
tools/retime.py takes/demo.cast demo.cast
tools/make-poster.sh          # poster, freezes 44.2s in
tools/make-poster.sh --card   # link preview, freezes 16s in
tools/make-gif.py             # demo.gif and demo-still.png
```

Those frozen frames suit this recording specifically, so a new one needs new numbers: pass
seconds to `make-poster.sh`, or edit the constants at the top of `make-gif.py`. All of them are
times in the retimed `demo.cast`, and so is the length on the play button in `demo.js`.

`make-poster.sh` drives the real player headlessly, in the same font and geometry the page
uses, so swapping the poster for the player moves nothing. The poster's frame is chosen to
show hax mid-task; playback still starts at the beginning of the recording, so the picture
changes on click even though the layout does not. It needs chromium and python3;
`make-gif.py` needs agg, Pillow, and the Source Code Pro and DejaVu fonts. If the new recording is not 80x30,
update the sizes near the top of `make-poster.sh` and the `aspect-ratio` on `.demo` in
`style.css` to match.

## The excerpts

The terminal excerpts beside the feature rows are text, not images, so they stay sharp and
selectable. Each is a screen from a real 80x30 recording, its SGR colors mapped to the `t-*`
classes in `style.css`: a GLM session through OpenRouter for the scrollback (its middle trimmed
to `⋮`) and for one page of its Ctrl+T transcript, and a llama.cpp session caught while its second
prompt is being processed. Only the shell prompts around a session are added, since a recording
of `hax` alone starts after them. The source recordings are not in this repository.

## The talk

The "The talk" section links the Ubuntu Summit 26.10 talk on YouTube rather than embedding
YouTube's player, which would load Google's scripts and cookies on every visit, played or not.
`talk.jpg` is the video's own title card (`maxresdefault.jpg` from YouTube's image host), so
the link shows the same picture YouTube does; its duration badge sits in the card's empty
bottom-right corner, and the length in it is typed in `index.html`.

`hax-ubuntu-summit-26.10.pdf` is the deck as the video shows it: `make preview` in the talk's
slides repository renders it through LibreOffice with full-resolution, lossless images, the
same PDF the video's slide frames were cut from. Google Slides' own export downsamples the
screenshots and stores them as JPEG. Render it on Linux with static instances of Ubuntu Sans
(upstream's release `ttf/`) and the classic Ubuntu 0.83 family: LibreOffice on macOS does not
see the variable fonts, and on Linux it lays out with variable Ubuntu Sans but draws
Liberation Sans in its place.

## The star count

The GitHub link in the navigation shows the repository's star count, fetched from GitHub's
REST API by `stars.js`. The API needs no token for public repositories and allows cross-origin requests,
but limits each visitor's IP to 60 calls an hour, so the formatted count is kept in
`localStorage` and refetched only after ten minutes.

`stars.js` is deferred, which can let the page paint first, so a small inline script right
after the navigation copies the cached count into place before the first paint and a reload
shows no change. Only a first visit waits on the request, with the slot blank meanwhile.
`stars.js` formats the count the way GitHub's own pages do, so the two never disagree: the
whole number below 1000, otherwise thousands to one decimal place as JavaScript's `toFixed`
rounds them (`1.1k` for 1058, `1.9k` for 1950, `10.0k`). The slot reserves four characters,
so filling it does not move the bar. When the request fails with nothing cached, it reads
`Star`. Without JavaScript the slot is hidden.

The star is Octicons' outline star, whose outline sits 0.67 units above the middle of its
16-unit box; its `viewBox` starts at `-0.67` so it centers on the text like the other icons.

## The manual

`man/` holds hax's man pages as web pages, rendered from the release pinned in
`tools/hax-version`. The home page names the same release twice, in the navigation's version
link and in the hero's binary downloads, so the script writes both, each between its own
`begin release NAME` and `end release NAME` comments in `index.html`. A release that does not
ship every linked binary fails the render rather than leaving the page with a dead download.
To move to a new release, or to re-render after changing the renderer:

```sh
tools/make-man.py 0.8.0   # render that release, then pin it
tools/make-man.py         # re-render the pinned release
```

The script downloads the release's source tarball, checks it against the release's
`SHA256SUMS`, and builds its `man` target with meson, so the pages are exactly what that
release's `man hax` shows, whatever their number or names. Configuring a hax build needs meson,
ninja, a C compiler, and the libcurl and jansson headers, though only the man pages get built.
The script then converts the roff to HTML itself. It knows just the requests and escapes hax's
pages use and stops at anything else, so a release whose pages need something new fails here
rather than rendering wrong. `--build ../hax/build` renders a local hax build instead, to
preview unreleased docs; don't commit that.

The layout follows man's own: headings flush left, text indented 7 columns, tags beside their
text when they fit. Widths are in `ch` so they stay columns — at most 100 to a line — while the
browser reflows the text. Below 640px every tag takes its own line and the indents shrink.
Hyphens that roff would not break at (options, paths) are kept on one line, so `--model` never
splits. Styles live in `man.css`, layered over `style.css`.

## OAuth client metadata

`hax-mcp.json` is the [Client ID Metadata
Document](https://datatracker.ietf.org/doc/draft-ietf-oauth-client-id-metadata-document/) that
identifies [hax-mcp](https://github.com/OleksandrChekhovskyi/hax-mcp) to OAuth authorization
servers: its URL is hax-mcp's `client_id`, and servers fetch it during login. Authorization
servers compare that URL as an exact string and treat any other URL as a different client, so
the file must stay at this path. Its `client_id` must match the URL exactly, and its
`redirect_uris` must list the loopback ports hax-mcp listens on (`REDIRECT_PORTS` in its
source); servers reject a login whose redirect is not listed.

## Checks

The scripts in `tools/` follow hax's Python conventions, with the same `ruff.toml` and
`ty.toml`. Before committing a change to one:

```sh
ruff format tools/
ruff check .
ty check
```

## License

MIT, see [LICENSE](LICENSE). Third-party files keep their own licenses, each in a
`<component>.LICENSE` beside them: asciinema-player in `vendor/` (Apache-2.0) and Source Code
Pro in `fonts/` (SIL Open Font License).
