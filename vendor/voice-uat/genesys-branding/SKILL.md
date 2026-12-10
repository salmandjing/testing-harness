---
name: genesys-branding
description: >-
  Genesys brand guidelines and assets — colors, fonts, logos, icons, and graphics — for creating anything Genesys-branded. Use when designing or building Genesys-branded material: slides, web pages, UI, emails, diagrams, social posts, one-pagers, or any deliverable that must match the Genesys visual identity, or when the user asks for Genesys colors, fonts, logos, or icons.
---

# Genesys Branding

Everything needed to create on-brand Genesys material. Bundled real assets live in `assets/`. Deep references: [colors](reference-colors.md), [typography](reference-typography.md), [assets](reference-assets.md), [messaging & voice](reference-messaging.md).

Source: [Genesys Brand Guidelines](https://brand.genesys.com/guidelines/guide/07a23dcc-3bfe-4100-8e0b-302e89e13472).

## Core palette (screen: HEX/RGB · print: CMYK)

| Role | Name | HEX |
|------|------|-----|
| Primary accent | Genesys Orange | `#FF451A` |
| Dark | Navy | `#152550` |
| Dark accent | Azure | `#2243A2` |
| Light | Arctic | `#B1CADA` |
| Neutral base | Nimbus | `#F9F8F5` |
| Neutral shade | Nimbus Shade | `#F1EFEA` |
| Secondary (sparingly) | Patina / Amber | `#18CAA8` / `#F7AD00` |

**Color balance is the #1 rule:** neutrals (Nimbus/white/Arctic) dominate; Navy, Genesys Orange, and Azure are **accents**. Orange is never the dominant field. Full palette, tints/shades, and gradient in [reference-colors.md](reference-colors.md).

Gradient = **Arctic → Nimbus** only, diagonal, contained in a pill/circle, on light backgrounds.

## Typography

**Roboto** for everything (Meiryo UI = Japanese, Noto Sans = Korean, Aptos = MS Office fallback). Hierarchy: H1 72/Medium, H2 48/Semibold, H3 32/Semibold, body 24/Medium, CTA 24/Bold. Full type scale in [reference-typography.md](reference-typography.md).

## Design tokens (drop-in)

```css
:root {
  --gen-orange: #FF451A;
  --gen-navy: #152550;
  --gen-azure: #2243A2;
  --gen-arctic: #B1CADA;
  --gen-nimbus: #F9F8F5;
  --gen-nimbus-shade: #F1EFEA;
  --gen-patina: #18CAA8;
  --gen-amber: #F7AD00;
  --gen-white: #FFFFFF;
  --gen-black: #000000;
  --gen-gradient: linear-gradient(135deg, #B1CADA 0%, #F9F8F5 100%);
  --gen-font: "Roboto", Arial, sans-serif;
}
body { background: var(--gen-nimbus); color: var(--gen-navy); font-family: var(--gen-font); }
.gen-accent { color: var(--gen-orange); }
```

```html
<link href="https://fonts.googleapis.com/css2?family=Roboto:ital,wght@0,400;0,500;0,600;0,700;1,400&display=swap" rel="stylesheet">
```

## Assets — `assets/` (SVG = web · PNG = transparent · EPS = print)

- **`logos/flagship-primary/`** — main Genesys logo, 4 color variants × SVG/PNG/EPS.
- **`logos/logomarks/`** — "Adaptive g" symbol only (Orange/Black/White + outline).
- **`logos/genesys-ai/`**, **`logos/genesys-cloud/`**, **`logos/genesys-cloud-logomarks/`** — sub-brand logos.
- **`icons/illustrative/`** (112) — hi-fi icons w/ intelligence-lens depth, Light BG + Dark BG.
- **`icons/functional/`** (250) — flat monochrome glyphs (recolor via `fill`/`currentColor`).
- **`icons/social/`** (24) — social platform icons.
- **`graphics/`** — orchestration threads, orchestration loop, bowtie, journey braid + `graphics/motion/` (4 MP4s) + `graphics/usage/` (thread rules).
- **`little-gc/`** — Little GC™ mascot (Level 3 poses), the face of Genesys Cloud AI.

Full inventory, naming patterns, and selection rules: [reference-assets.md](reference-assets.md).

## Brand voice & boilerplate

Vision: *deliver the power of empathy to every experience.* Voice is **warm, approachable, modern, empathetic**. Approved boilerplate, short versions, principles, and values are in [reference-messaging.md](reference-messaging.md). Positioning: **AI-Powered Experience Orchestration** platform, **Genesys Cloud™**, **agentic AI**. Marks: Genesys®, Genesys Cloud™, Little GC™.

## Logo usage rules

- **Full-color** logo on **White / Nimbus / light** backgrounds.
- **White** logo on **Navy / Azure / dark** backgrounds.
- One-color (black/white) logos only when full color is technically impossible.
- **Clear space** = the width of the logomark (the "g") on all sides. **Minimum size** = 10% of page width (never below **90px** wide).
- **Never**: add the "g" to the wordmark, recolor into accent/gradient/stroke/shadow, skew/stretch, move the logomark to the opposite side or below the wordmark, use an outdated logo, or place the logo into/onto a scene or busy image. (12 documented misuses — see [reference-assets.md](reference-assets.md).)

## Icon usage rules

- Match icon variant to background: **Light BG** icon on light, **Dark BG** icon on dark (illustrative/social). The lens/depth effect breaks on the wrong background.
- Functional icons are monochrome — set their color to a brand color that reads on the background.

## Signature elements

- **Harmonized shapes** — ovals/circles from the adaptive "g"; use as image windows. Adaptive "g" at macro: keep 80% visible, crop ≤2 sides, prefer the outline version.
- **Intelligence lens** — translucent "glass" container for text over imagery/gradient; conveys clarity, openness, and trust. Use **light glass on light**, **dark glass on dark**. Effect is built in design software (Figma), not native to PowerPoint/Illustrator.
- **Orchestration threads** — keep to ≤20% of the visible area; 3D threads on Nimbus/neutral; can sit inside an Arctic-gradient shape. Available static and as **motion** (`graphics/motion/`).
- **Little GC™** — mascot for **Genesys Cloud AI only**; represents Levels of Orchestration (Agentic AI at L4, fully activated at L5 = Universal Agentic Orchestration).

## Workflow for a branded deliverable

1. Start from a light **Nimbus** canvas; set type in **Roboto** using the hierarchy above.
2. Keep the field neutral; add **Genesys Orange / Navy / Azure** as small accents (respect color balance).
3. Place the correct **logo** variant for the background from `assets/logos/`.
4. Pull **icons** from `assets/icons/` (matching light/dark variant).
5. Optionally add a signature graphic (threads / intelligence lens / harmonized shape) per the rules above.
6. Verify against the color-balance and logo rules before finishing.

To refresh or add assets from the portal headlessly, see [scripts/README.md](scripts/README.md).
