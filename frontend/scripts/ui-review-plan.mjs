/**
 * Viewports and review groups for a screenshot pass.
 *
 * iPhone 17 (2025) is 402 by 874 CSS pixels. The 14-inch MacBook Pro default
 * scaled screen is 1512 by 982 CSS pixels. Shots are taken at
 * deviceScaleFactor 1, so the file is that CSS view and not a 3x bitmap.
 * The viewport is the page, the same convention as the device presets in
 * playwright.mobile.config.ts: the full logical screen, with browser chrome
 * left out.
 *
 * Five groups is the cap. A reviewer reads one group from the manifest.
 */

export const FROZEN_AT = "2026-06-15T15:00:00.000Z";

export const VIEWPORTS = [
  {
    id: "iphone-17",
    label: "iPhone 17",
    width: 402,
    height: 874,
    deviceScaleFactor: 1,
    isMobile: true,
    hasTouch: true,
    userAgent:
      "Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Mobile/15E148 Safari/604.1",
  },
  {
    id: "macbook-pro-14",
    label: "MacBook Pro 14",
    width: 1512,
    height: 982,
    deviceScaleFactor: 1,
    isMobile: false,
    hasTouch: false,
    userAgent:
      "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
  },
];

function surface(id, route, expects, extra = {}) {
  return { id, route, expects, auth: true, ...extra };
}

export const GROUPS = [
  {
    id: "account",
    title: "Login, shell, and settings",
    surfaces: [
      surface(
        "login",
        "/login",
        "The sign-in form is fully on screen. On the phone, no illustration covers the fields. On the laptop, the form is one readable column.",
        { auth: false },
      ),
      surface(
        "settings",
        "/settings",
        "Settings is one list under the page title. On the phone, rows wrap instead of running off the right edge. On the laptop, the rail sits beside the list.",
      ),
      surface(
        "shell-nav",
        "/settings",
        "The phone navigation sheet is open and lists the product sections.",
        { openNav: true, viewports: ["iphone-17"] },
      ),
    ],
  },
  {
    id: "work",
    title: "Chat, to-dos, library, and projects",
    surfaces: [
      surface(
        "chat",
        "/chat",
        "The composer stays on screen. On the phone, the thread does not sit under the top bar and the page does not scroll sideways.",
      ),
      surface(
        "todos",
        "/todos",
        "The to-do page has a title and a way to add one. On the phone, cards stack in one column. On the laptop, the list lines up with the title.",
      ),
      surface(
        "library",
        "/library",
        "Library has a title and its files or empty state. On the phone, names wrap or scroll inside the page, not the document.",
      ),
      surface(
        "projects",
        "/projects",
        "Projects has a title and its list or empty state. On the phone, cards stack. The tab row, when present, does not widen the page.",
      ),
    ],
  },
  {
    id: "code",
    title: "Repositories, reviews, sessions, and productivity",
    surfaces: [
      surface(
        "repos",
        "/repos",
        "Repositories has a title and its list or empty state. On the phone, repository names wrap and the page scrolls only vertically.",
      ),
      surface(
        "reviews",
        "/reviews",
        "Reviews has a title and its inbox or empty state. On the phone, the merge verdict is not stuck off-screen in a sideways scroller.",
      ),
      surface(
        "sessions",
        "/transcripts",
        "Sessions has a title and its list or empty state. On the phone, filters stay on screen and rows do not overflow.",
      ),
      surface(
        "productivity",
        "/productivity",
        "Productivity has a title and its summary or empty state. On the phone, the metric tiles stack. On the laptop, they share one row.",
      ),
    ],
  },
  {
    id: "reading",
    title: "Session reading and pull request fixtures",
    surfaces: [
      surface(
        "sessions-fixture",
        "/transcripts-ia-fixture?theme=light",
        "A synthetic session list is visible, with dates and rows. On the phone, the list is one column. On the laptop, the facet rail sits beside it.",
      ),
      surface(
        "session-fixture",
        "/transcript-preview?theme=light",
        "A synthetic conversation is visible. On the phone, the first turn is not covered by a find bar. The column fits the viewport height.",
      ),
      surface(
        "pr-fixture",
        "/pr-companion-state-fixture",
        "A synthetic pull request is visible. On the phone, the page scrolls one way. On the laptop, the diff is readable without a second page scrollbar.",
      ),
    ],
  },
  {
    id: "network",
    title: "Sales, inquiries, and leads",
    surfaces: [
      surface(
        "sales",
        "/sales",
        "Sales has a title and its roster or empty state. On the phone, an organization name stays readable. On the laptop, the table lines up with the title.",
      ),
      surface(
        "inquiries",
        "/inquiries",
        "Inquiries has a title and its list or empty state. On the phone, each inquiry is a card with the full sentence visible. On the laptop, the table is one width.",
      ),
      surface(
        "leads",
        "/leads",
        "Leads has a title and its table or empty state. On the phone, the first columns stay readable. Controls match the rest of the app.",
      ),
    ],
  },
];

export function shotsPlanned() {
  const all = VIEWPORTS.map((viewport) => viewport.id);
  const shots = [];
  for (const group of GROUPS) {
    for (const item of group.surfaces) {
      const allowed = item.viewports ?? all;
      for (const viewport of allowed) {
        shots.push({
          group: group.id,
          surface: item.id,
          viewport,
          route: item.route,
          expects: item.expects,
        });
      }
    }
  }
  return shots;
}

export function reviewPrompt(groupId, manifestPath) {
  const group = GROUPS.find((item) => item.id === groupId);
  if (!group) throw new Error(`unknown review group: ${groupId}`);
  return [
    `You are scoring the ${group.title} group (${group.id}) from screenshots only.`,
    `Read ${manifestPath} and open only the PNG paths whose group is ${group.id}.`,
    "Score each surface from its iPhone 17 shot and its MacBook Pro 14 shot. shell-nav is phone only.",
    "Metrics, each 1 to 10: hierarchy, progressive_disclosure, consistency, contrast, accessibility, proximity, alignment, phone.",
    "overall is the minimum. Phone is scored from the iphone-17 shot.",
    "The capture stubs /api/proxy to empty JSON and freezes time at 2026-06-15T15:00:00Z. An empty list, a Loading or Checking line, or a static grey skeleton on a live route is the stub, not a defect. Fixture routes (group reading) render synthetic content, so empty there is a defect.",
    "Score only shots present in the manifest. A surface with no PNG in this run is already a 9 and is out of scope.",
    "Ignore an orange Next.js N insight chip if one is still in a corner. It is the dev overlay, not the product.",
    "Do not browse the app. Do not read or search the repository. Open the PNG files and return JSON only.",
    "Return one JSON object and nothing else:",
    '{"group":"' +
      group.id +
      '","surfaces":[{"surface":"","scores":{"hierarchy":0,"progressive_disclosure":0,"consistency":0,"contrast":0,"accessibility":0,"proximity":0,"alignment":0,"phone":0},"overall":0,"worst":"","fixes":[]}]}',
    "fixes is empty when overall is 9 or more. Each fix is a file path and a one-line change.",
  ].join("\n");
}
