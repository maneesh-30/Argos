# Accessibility

Argos is meant for first-time Indian investors as much as for analysts, so the interface aims at
**WCAG 2.1 level AA**. This page says what the app does, how it was checked, and where it still falls
short. It describes `app.py` and `.streamlit/config.toml` as they are in this repository.

## How it was checked

- `tests/test_app.py` drives the real app with Streamlit's `AppTest` (offline, snapshot data) and asserts:
  the plain-language summary is the first thing in the main area, headings are present for every
  section, every input has a visible label and help text, every chart has a title and a text
  alternative, and up/down changes are shown with symbols and words.
- Contrast ratios below were computed with the WCAG 2.1 relative-luminance formula from the colours
  pinned in `.streamlit/config.toml` and in `app.py`.
- Not done: a full audit with a screen reader (NVDA, JAWS, TalkBack) or with automated tools such as
  axe on the running page. See "Known limits".

## Checklist (WCAG 2.1 AA)

| Criterion | Status | What Argos does |
|---|---|---|
| 1.1.1 Non-text content | Met | The waterfall chart has a descriptive title, a "Chart summary" caption that lists every step in words (for example "3-month momentum ▲ up 3.0 pp"), and a "Chart as text: table of the same numbers" expander with the same data. The read-aloud button has an `aria-label`. Emojis are decoration next to words, never the only label. |
| 1.3.1 Info and relationships | Met | One `h1` page title, `h2` for each section (Headline numbers, Verdict, Debate, Security gate, Portfolio & risk, Evidence, How it works), `h3`/`h4` below them, in order. Tables are real data tables (`st.dataframe`). |
| 1.3.3 Sensory characteristics | Met | Instructions never rely on colour or position alone ("press Run / Re-run analysis"). |
| 1.4.1 Use of colour | Met | Gate status is a word ("blocked", "sanitized", "unverified", "contradicted", "accepted") next to its emoji. Chart bars carry ▲/▼ and a signed number. Changes vs the last run say "▲ up" / "▼ down". Stress tests say "✅ yes" / "❌ no"; risk limits say "within limit" / "over limit". Evidence polarity is "+ positive" / "− negative" / "0 neutral". |
| 1.4.3 Contrast (minimum) | Met for theme colours | See the contrast table below. |
| 1.4.4 Resize text | Expected, not separately tested | Streamlit uses relative units and browser zoom works; we have not run a formal 200% zoom check. |
| 1.4.10 Reflow | Partly | Columns stack on narrow screens. Wide data tables scroll horizontally inside their own frame. |
| 1.4.11 Non-text contrast | Met | Primary button fill and focus/accent colour `#DC3545` is 4.17:1 against the background. Chart bars are 8.19:1, 8.39:1 and 11.77:1. |
| 2.1.1 Keyboard | Met | Every control is a native Streamlit widget (select box, radio, text input, text area, buttons, tabs, expanders), all reachable with Tab and usable with Enter/Space/arrow keys. No custom mouse-only controls. |
| 2.4.2 Page titled | Met | Browser title "Argos · AI research desk". |
| 2.4.6 Headings and labels | Met | Every input has a visible, descriptive label (none use `label_visibility="hidden"`); limits are in the label or help text, for example "Feed item text (up to 2,000 characters)". |
| 3.1.1 / 3.1.2 Language | Partly | The page is English. The "हिंदी" mode shows the beginner summary in Hindi and reads it aloud with `lang="hi-IN"`; Streamlit does not let us set a `lang` attribute on the Hindi paragraph itself. |
| 3.3.1 Error identification | Met | Rejected Market Shock input shows a message that names the problem ("Not added: the link must be a plain http:// or https:// address"). |
| 3.3.2 Labels or instructions | Met | Help text on every input explains what to type and the limits. |
| 4.1.2 Name, role, value | Met (native widgets) | Streamlit widgets expose their label and state to assistive technology. The read-aloud button is a real `<button>` with an `aria-label`. |

## Contrast ratios (measured)

Theme colours are pinned in `.streamlit/config.toml` (dark theme).

| Foreground | Background | Ratio | AA normal text (4.5:1) |
|---|---|---|---|
| Text `#FAFAFA` | Background `#0E1117` | 18.11:1 | Pass |
| Text `#FAFAFA` | Panels/sidebar `#262730` | 14.22:1 | Pass |
| White button text `#FFFFFF` | Primary `#DC3545` | 4.53:1 | Pass |
| Primary `#DC3545` | Background `#0E1117` | 4.17:1 | Pass for UI components and large text (3:1) |
| Chart "up" bars `#56B4E9` | Background `#0E1117` | 8.19:1 | Pass |
| Chart "down" bars `#E69F00` | Background `#0E1117` | 8.39:1 | Pass |
| Chart totals `#CCCCCC` | Background `#0E1117` | 11.77:1 | Pass |

The primary colour was changed from Streamlit's default `#FF4B4B` because white text on it is only
3.3:1. The chart colours come from the Okabe-Ito palette, which stays distinguishable with the common
forms of colour blindness; blue = pushes the chance up, orange = pulls it down, and the ▲/▼ symbols carry
the same meaning without colour.

## Plain language and beginners

- **Plain-language summary first.** The first line under the title answers the question in one
  sentence: the chance, the call, how many items the gate kept out, and "not investment advice".
- **Riya mode (default).** A beginner explanation: what the percentage means ("if we made 10 calls like
  this one, about N would come true"), what pushes it up or down, what was ignored, and a caution.
- **Analyst mode** shows the judge's thesis; the scoring engine, not the language model, sets the number.
- **हिंदी mode** gives the same beginner summary in Hindi.
- **Read aloud.** The "🔊 Listen" button uses the browser's built-in speech synthesis (English `en-IN` or
  Hindi `hi-IN`, following the mode). Nothing is sent to a server.

## Safe rendering (also an accessibility concern)

Untrusted text (headlines, pasted feed items, source names, links, AI-written sentences) is escaped by
`argos/ui_safety.py` before display, so it cannot inject fake headings, hidden links or styling that would
confuse a screen-reader user. Only `http`/`https` links are ever clickable.

## Known limits

- No screen-reader or axe audit of the running page has been done yet; results are from code review and
  `AppTest` assertions.
- Plotly charts are not themselves screen-reader friendly. The caption and the table expander are the
  accessible version; the interactive chart is a visual extra.
- Streamlit's `st.metric` colours deltas green/red. The "P(beats Nifty 50)" delta also says "▲ up" /
  "▼ down" in words and Streamlit adds an arrow icon, so colour is not the only signal, but the colours
  are Streamlit's and not ours to choose.
- The read-aloud button sits in an iframe (a Streamlit requirement for custom HTML), which adds one extra
  Tab stop. Voice quality and Hindi support depend on the voices installed in the user's browser/OS.
- Caption text is drawn by Streamlit at reduced opacity; we estimate about 7.9:1, which passes, but we do
  not control that value.
- Wide tables (Security gate, Evidence) scroll sideways on phones instead of reflowing.
- Only the dark theme has been measured; a light theme was not checked.
