# SecurePulse design system

Applies to the command website, owner app and marshal app.

Direction informed by [UI/UX Pro Max](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill), retrieved 5 December 2026, revision `81926e8`. The local `security operations dashboard` search recommended an application shell, status strip, primary workspace and detail panel with minimal enterprise styling. Its palette match was the adjacent password-manager category; the palette below adapts it to property security and outdoor mobile response. These implementation values supersede that generated recommendation.

## Visual language

Use a navy workspace shell, white surfaces on a cool background, and teal primary actions. Reserve red for urgent dispatch and errors; use amber for attention and interrupted connections. Every state also needs a text label. Keep live camera footage on a dark surface.

| Role | Value |
| --- | --- |
| Background | `#F3F6FA` |
| Surface | `#FFFFFF` |
| Navy | `#10263F` |
| Primary text | `#172C45` |
| Secondary text | `#52657B` |
| Divider | `#DCE4ED` |
| Input boundary | `#8E9EB1` |
| Primary action | `#087F79` with white text |
| Secondary action | `#E8F5F2` with `#076B65` text |
| Danger | `#A61C30` with white text |
| Danger surface | `#FFF0F2` |
| Warning | `#785000` on `#FFF5DF` |

Web tokens: `backend/dashboard/src/design.css`. Native tokens: each app's `theme.ts`. Keep the two native token files aligned; they are duplicated to keep the Expo projects independently buildable.

## Typography and spacing

Use system fonts for offline rendering, native scaling and no remote-font dependency. Web uses Segoe UI with system fallbacks; native uses the platform default. Body text is 16px, with 1.5 line height. Secondary native metadata may use 13px; labels and navigation use at least 12px. Screen titles use 30–32px and section headings 20px. Use 4/8px spacing increments, 20–24px card padding, and 12–18px corner radii.

## Layout and interaction

- Web: desktop navigation rail; page title; four-part summary strip; emergency dispatch; view controls; camera workspace and activity panels. At 1150px stack monitoring panels; at 760px hide the rail and retain view buttons. Summary becomes two columns on phones.
- Owner: property context; urgent dispatch; quick actions; metrics; recent alerts. Persistent labeled navigation for Overview, Alerts, Cameras and Account preserves existing deep links and back navigation. Settings and report history remain available from the overview.
- Marshal: shift controls; incoming alarm; workload counts; assignment cards. Highlight offered assignments and label severity and expiry. Keep response progress, evidence, team coordination and review actions available on the response screen.
- Native content is limited to 760px on tablets, with wrapping and system font scaling. Bottom navigation occupies layout space and respects safe areas.
- Shared native buttons are at least 54px high. Web controls are at least 44px. Keep visible keyboard focus, labeled form fields, disabled semantics and pressed feedback.
- Use Lucide for web icons and labeled native navigation. Avoid decorative animation in response flows. Web transitions respect reduced motion.
- Light surfaces are the shipped theme. Navy areas use explicit light foregrounds; this change does not add a selectable dark theme.

## Verification

Use the existing browser workflow tests and screenshot review, plus responsive checks at 375, 768 and 1440px and landscape. Type-check both native apps and run the owner application's screen and unit tests. Native simulator/device review is still needed for large system text, screen readers, keyboard and safe-area behavior on actual devices.

Checked on 5 December 2026 before integration with newer main changes:

- Web production build and three geometry unit tests passed. Lint exits successfully with two existing warnings in `OperatorWorkspace.tsx`.
- All 19 existing browser workflows passed across the main run and a focused rerun. The report-to-marshal completion test timed out once waiting for an update, then passed unchanged on rerun. Tests used installed Microsoft Edge through `PLAYWRIGHT_CHROME_CHANNEL=msedge` because the bundled Chromium executable was unavailable.
- Four added responsive cases passed at 375x812, 768x1024, 1440x1000 and 812x375 with reduced motion, no horizontal overflow, working filters and keyboard skip navigation. Existing screenshot acceptance also passed; images are in the ignored `backend/dashboard/playwright-report/screenshots` directory.
- Owner app: 25 unit tests and 24 existing navigation/screen/runtime tests passed; the new bottom-navigation test also passed. Both apps passed TypeScript checks and Android/iOS Metro bundle exports. Exports went to temporary directories, not release builds or deployment.
- Native device/simulator visual and assistive-technology checks remain unverified. No deployment was performed.

Publication integration on top of `bebfcf9`: preserved localization, SOS confirmation/cancellation, alarm acknowledgement, and response fixes already on main. Upstream had removed the onboarding screen, so it was not reintroduced. The integrated tree passed the production web build, lint (existing localization/export and test-variable warnings), three geometry tests, all 24 Chromium/Edge browser tests, both mobile type checks, 25 owner unit tests, 30 owner navigation/screen/runtime tests, and eight marshal tests. Android/iOS exports above describe the pre-integration tree; they were not repeated for this integration.
