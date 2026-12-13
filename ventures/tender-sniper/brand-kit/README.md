# Open IT Tenders — Brand Kit (`v1.0`)

## Concept
**OIT Structural Monogram:** A machined 4:3 `O+T` monolith fused by a single load-bearing top crossbar, framing a Sovereign Teal / Sky Signal `I` pillar inside uniform 38-unit architectural reveals.

## 60 / 30 / 10 Brand Colour System
| Share | Role | Dark Mode (Default) | Light Mode (Paper) | Usage |
|---|---|---|---|---|
| **60%** | Dominant Ground & Ink | `#0B0F17` bg · `#121826` surface · `#F3F4F6` ink | `#F6F5F1` bg · `#FFFFFF` surface · `#111827` ink | Canvas, reading surfaces, body copy, `O+T` primary mark |
| **30%** | Brand Primary (Sovereign Teal) | `#2694BC` (`5.5:1`) | `#0B4F6C` (`8.2:1`) | Focal `I` pillar in logo, links, active states, secondary structural highlights |
| **10%** | Complementing Accent (Brass / Ochre) | `#F59E0B` (`8.9:1`) | `#B45309` (`4.6:1`) | Primary conversion CTAs, active progress bars, high-intent match accents |

## Pick the Right File
| Context | File |
|---|---|
| Dark website header / dark slide | `svg/lockup/lockup-horizontal-dark.svg` |
| Light document / white letterhead | `svg/lockup/lockup-horizontal-light.svg` |
| Square social avatar (X, LinkedIn, GitHub) | `png/avatar-dark-800.png` or `png/avatar-light-800.png` |
| Browser favicon (auto dark/light tab) | `svg/icon/favicon.svg` + `png/favicon.ico` + `png/apple-touch-icon-180.png` |
| Inline CSS-themed UI mark | `svg/themed/mark-themed.svg` *(inline `<svg>` only — renders black if used in `<img>`)* |
| 1-colour print / stamp / laser engraving | `svg/mark/mark-mono-dark.svg` or `svg/mark/mark-mono-light.svg` |
| Animated logo (Slack, email signature, decks) | `gif/oit-mark-dark.gif` or `gif/oit-mark-light.gif` |
| Open Graph / link preview card (1200×630) | `social/og-image-1200x630.png` |
| LinkedIn company cover banner (1584×396) | `social/linkedin-banner-1584x396.png` |
| X / Twitter profile header (1500×500) | `social/x-banner-1500x500.png` |

## HTML Favicon Snippet
```html
<link rel="icon" href="/favicon.svg" type="image/svg+xml" />
<link rel="icon" href="/favicon.ico" sizes="any" />
<link rel="alternate icon" href="/favicon-32.png" sizes="32x32" />
<link rel="apple-touch-icon" href="/apple-touch-icon.png" />
```

## Known Limitations
- In strict 1-bit monochrome below `16px` without the wordmark, the two right-hand verticals under the top beam can compress slightly under heavy embroidery ink-gain; always use the small-size sibling (`svg/icon/favicon.svg`) at `16px–32px` and keep physical embroidery at `>= 18mm` width.
