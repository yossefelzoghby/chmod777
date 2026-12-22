# chmod777 design guide

## Visual language
- Neutral cloud-management layout: deep navy sidebar, light slate background, white surfaces, indigo primary actions. Dark mode uses the same layout and semantic colors.
- System sans-serif, compact tables, restrained corner radii, visible focus indicators, 14 px base text. Resource names and important totals are visually emphasized. All states have text, not color alone.
- Layout: fixed, independently scrolling navigation; sticky topbar; cards and two-column dashboard on desktop; accessible mobile drawer and stacked forms on smaller screens. Tables scroll horizontally instead of clipping columns.
- Buttons: primary for main task, secondary for alternatives, danger for irreversible or disruptive actions. Disabled controls convey unavailable actions; backend authorization is always authoritative.
- Fields: visible labels, units, minimums and inline help. Errors use role=alert; notices use role=status. Native dialogs trap focus and restore it when closed. Prefer text over animation; reduced-motion CSS is included.
- User and admin routes have separate navigation. Search exposes only current permitted pages and resources. Command palette opens with Ctrl+K / Cmd+K.
- Numbers: CT virtual credits, GiB in UI, MiB sent as integer to the API; UTC ISO timestamps from the API displayed in local time. Unavailable metrics are not zero.
- OS cards use local typographic family marks rather than official OS logos; official artwork may be added after license review.

## Accessibility verification still required
Keyboard-only navigation, focus restoration after asynchronous route changes, screen reader testing, full contrast audit, mobile touch console and zoom testing must be completed with an installed browser build. The CSS and semantic structure are implemented; no accessibility certification is claimed.
