#!/usr/bin/env python3
"""Generate self-hosted forensic GitHub profile SVG cards using only Python stdlib."""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CARDS = ROOT / "assets" / "cards"
README_PATH = ROOT / "README.md"
DATA_PATH = ROOT / "profile-data.json"

OWNER = os.getenv("PROFILE_LOGIN", "ajeem-suban").strip() or "ajeem-suban"
API = "https://api.github.com/graphql"
REQUEST_TIMEOUT = 30
MAX_REPO_PAGES = 20
MAX_UPSTREAM_PAGES = 5

BG, PANEL, RED, TEXT, MUTED, GRID = (
    "#0A0A0B",
    "#111114",
    "#E01B24",
    "#E6EDF3",
    "#8B949E",
    "#29292F",
)

PROFILE_QUERY = """
query ProfileForensics($login: String!, $cursor: String) {
  user(login: $login) {
    login
    name
    url
    followers { totalCount }
    allPublicRepos: repositories(ownerAffiliations: OWNER, privacy: PUBLIC) {
      totalCount
    }
    forkedRepos: repositories(ownerAffiliations: OWNER, privacy: PUBLIC, isFork: true) {
      totalCount
    }
    repositories(
      ownerAffiliations: OWNER
      privacy: PUBLIC
      isFork: false
      first: 100
      after: $cursor
      orderBy: {field: UPDATED_AT, direction: DESC}
    ) {
      totalCount
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        name
        nameWithOwner
        stargazerCount
        forkCount
        primaryLanguage { name color }
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node { name color }
          }
        }
      }
    }
    contributionsCollection {
      totalCommitContributions
      totalIssueContributions
      totalPullRequestContributions
      totalRepositoryContributions
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
            weekday
          }
        }
      }
    }
  }
}
"""

UPSTREAM_QUERY = """
query Upstream($q: String!, $cursor: String) {
  search(query: $q, type: ISSUE, first: 100, after: $cursor) {
    issueCount
    pageInfo {
      hasNextPage
      endCursor
    }
    edges {
      node {
        ... on PullRequest {
          state
          mergedAt
          repository { nameWithOwner stargazerCount }
        }
      }
    }
  }
}
"""

PROJECTS_TABLE = """#### Projects

| Project | Focus |
| :-- | :-- |
| TAMIL-AI | Tamil NLP and RAG |
| CULLINAN-AI | Face recognition and personalized image generation |
| SECRAIN | Local-first AI second brain |
| THOTH | Knowledge and learning automation |
| TITAN | Personal AI workspace |
| VCH-AGENT | Predictive content intelligence |"""


def get_token() -> str:
    """Return a validated GitHub token from the environment."""
    token = (os.getenv("GITHUB_TOKEN") or "").strip()
    if not token:
        raise RuntimeError("GITHUB_TOKEN is missing or empty.")
    return token


def graphql(query: str, variables: dict, token: str | None = None) -> dict:
    """Execute a GitHub GraphQL query with timeout, rate-limit, and response validation."""
    auth_token = token if token is not None else get_token()
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        API,
        data=payload,
        headers={
            "Authorization": f"Bearer {auth_token}",
            "Content-Type": "application/json",
            "Accept": "application/vnd.github+json",
            "User-Agent": "ajeem-forensic-profile-generator",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace").strip()
        if exc.code == 401:
            raise RuntimeError("GitHub GraphQL authentication failed (HTTP 401): invalid or expired token.") from exc
        if exc.code in (403, 429):
            remaining = exc.headers.get("X-RateLimit-Remaining", "unknown") if exc.headers else "unknown"
            reset = exc.headers.get("X-RateLimit-Reset", "unknown") if exc.headers else "unknown"
            raise RuntimeError(
                f"GitHub GraphQL rate limit or permission error (HTTP {exc.code}, "
                f"remaining={remaining}, reset={reset}): {detail[:300]}"
            ) from exc
        raise RuntimeError(f"GitHub GraphQL HTTP {exc.code}: {detail[:300]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"GitHub GraphQL network error: {exc.reason}") from exc
    except (TimeoutError, OSError) as exc:
        raise RuntimeError(f"GitHub GraphQL request failed: {exc}") from exc

    try:
        body = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"GitHub GraphQL returned invalid JSON: {exc}") from exc

    if not isinstance(body, dict):
        raise RuntimeError("GitHub GraphQL returned an unexpected non-object response.")
    if body.get("errors"):
        raise RuntimeError("GitHub GraphQL errors: " + json.dumps(body["errors"]))
    data = body.get("data")
    if not isinstance(data, dict):
        raise RuntimeError("GitHub GraphQL response is missing 'data'.")
    return data


def fetch_profile_and_repos(login: str, token: str) -> tuple[dict, list[dict]]:
    """Fetch user profile metrics and all public non-fork repositories via pagination."""
    cursor = None
    user_data = None
    repos: list[dict] = []

    for _ in range(MAX_REPO_PAGES):
        data = graphql(PROFILE_QUERY, {"login": login, "cursor": cursor}, token=token)
        user = data.get("user")
        if not user:
            raise RuntimeError(f"GitHub user not found: {login}")
        if user_data is None:
            user_data = user
        repo_conn = user.get("repositories") or {}
        nodes = repo_conn.get("nodes") or []
        repos.extend(n for n in nodes if isinstance(n, dict))
        page_info = repo_conn.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")
        if not cursor:
            break

    assert user_data is not None
    return user_data, repos


def svg_start(title: str, subtitle: str = "", width: int = 490, height: int = 180) -> str:
    """Return the opening SVG tag and forensic card header."""
    header = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        f'<rect width="100%" height="100%" rx="12" fill="{BG}" stroke="{GRID}"/>'
        f'<text x="22" y="30" fill="{RED}" font-family="monospace" font-size="12" font-weight="700" letter-spacing="1.4">{escape(title.upper())}</text>'
    )
    if subtitle:
        header += f'<text x="22" y="49" fill="{MUTED}" font-family="sans-serif" font-size="10">{escape(subtitle)}</text>'
    return header


def svg_end() -> str:
    """Return the closing SVG tag."""
    return "</svg>"


def txt(x: float, y: float, value, size: int = 13, color: str = TEXT, weight: str = "400", family: str = "sans-serif") -> str:
    """Render an escaped SVG text element."""
    return f'<text x="{x}" y="{y}" fill="{color}" font-family="{family}" font-size="{size}" font-weight="{weight}">{escape(str(value))}</text>'


def rect(x: float, y: float, w: float, h: float, color: str, rx: int = 4) -> str:
    """Render an SVG rectangle element."""
    return f'<rect x="{x}" y="{y}" width="{max(0, w)}" height="{max(0, h)}" rx="{rx}" fill="{color}"/>'


def truncate(text: str, limit: int) -> str:
    """Truncate text cleanly with an ellipsis if it exceeds limit."""
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


def save_svg(name: str, body: str) -> None:
    """Write an SVG file under assets/cards/."""
    CARDS.mkdir(parents=True, exist_ok=True)
    (CARDS / name).write_text(body + "\n", encoding="utf-8")


def contribution_days(user: dict) -> list[dict]:
    """Flatten contribution calendar weeks into a chronological list of day dicts."""
    weeks = ((user.get("contributionsCollection") or {}).get("contributionCalendar") or {}).get("weeks") or []
    return [d for w in weeks for d in (w.get("contributionDays") or [])]


def streaks(days: list[dict]) -> tuple[int, int, int]:
    """Compute (current_streak, longest_streak, active_days) from calendar days."""
    if not days:
        return 0, 0, 0
    rows = sorted(days, key=lambda x: x["date"])
    counts = {date.fromisoformat(x["date"]): int(x["contributionCount"]) for x in rows}
    today = datetime.now(timezone.utc).date()
    cursor = today if counts.get(today, 0) > 0 else today - timedelta(days=1)
    current = 0
    while counts.get(cursor, 0) > 0:
        current += 1
        cursor -= timedelta(days=1)
    best = run = 0
    previous = None
    for d in sorted(counts):
        if counts[d] > 0:
            run = run + 1 if previous and d == previous + timedelta(days=1) else 1
            best = max(best, run)
        else:
            run = 0
        previous = d
    active = sum(1 for v in counts.values() if v > 0)
    return current, best, active


def render_rule() -> None:
    """Generate the forensic horizontal section divider rule.svg."""
    width, height = 900, 14
    mid_y = height // 2
    s = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        f'<line x1="0" y1="{mid_y}" x2="{width}" y2="{mid_y}" stroke="{GRID}" stroke-width="1"/>'
        f'<line x1="370" y1="{mid_y}" x2="530" y2="{mid_y}" stroke="{RED}" stroke-width="2"/>'
        f'<rect x="446" y="{mid_y - 4}" width="8" height="8" rx="1" fill="{RED}" transform="rotate(45 450 {mid_y})"/>'
        f'<rect x="358" y="{mid_y - 2}" width="4" height="4" fill="{MUTED}"/>'
        f'<rect x="538" y="{mid_y - 2}" width="4" height="4" fill="{MUTED}"/>'
        + svg_end()
    )
    save_svg("rule.svg", s)


def render_dossier(user: dict, days: list[dict], repos: list[dict]) -> None:
    """Generate dossier.svg with core account and repository metrics."""
    c = user["contributionsCollection"]
    total = c["contributionCalendar"]["totalContributions"]
    current, longest, active = streaks(days)
    stars = sum(r.get("stargazerCount", 0) for r in repos)
    forks = sum(r.get("forkCount", 0) for r in repos)
    public_count = (user.get("allPublicRepos") or {}).get("totalCount", user["repositories"]["totalCount"])
    metrics = [
        ("CONTRIBUTIONS", total),
        ("PUBLIC REPOS", public_count),
        ("STARS EARNED", stars),
        ("FORKS OF WORK", forks),
        ("FOLLOWERS", user["followers"]["totalCount"]),
        ("CURRENT STREAK", f"{current} DAYS"),
    ]
    s = svg_start("CASE FILE // SUBJECT DOSSIER", f"@{OWNER}  •  LIVE GITHUB DATA", 490, 190)
    for i, (label, value) in enumerate(metrics):
        col, row = i % 3, i // 3
        x, y = 22 + col * 155, 88 + row * 65
        s += rect(x, y - 25, 140, 48, PANEL, 7)
        s += txt(x + 11, y - 7, label, 9, MUTED, "700", "monospace")
        s += txt(x + 11, y + 12, value, 17, TEXT, "700")
    s += txt(22, 177, f"LONGEST STREAK: {longest} DAYS   •   ACTIVE DAYS: {active}", 9, MUTED, "700", "monospace")
    save_svg("dossier.svg", s + svg_end())


def compute_languages(repos: list[dict]) -> tuple[list[tuple[str, int]], dict[str, str], int]:
    """Aggregate byte counts and colors across repositories."""
    totals: Counter[str] = Counter()
    colors: dict[str, str] = {}
    for repo in repos:
        edges = ((repo.get("languages") or {}).get("edges")) or []
        for edge in edges:
            node = edge.get("node") or {}
            name = node.get("name")
            size = edge.get("size") or 0
            if not name or size <= 0:
                continue
            totals[name] += size
            colors[name] = node.get("color") or RED
    return totals.most_common(6), colors, sum(totals.values())


def render_languages(repos: list[dict]) -> None:
    """Generate languages.svg showing top language distribution."""
    top, colors, total_bytes = compute_languages(repos)
    maximum = max((v for _, v in top), default=1) or 1
    s = svg_start("LANGUAGE FORENSICS", "Byte distribution across public, non-fork repositories", 490, 205)
    if not top:
        s += txt(22, 105, "No language byte data reported by GitHub.", 11, MUTED)
    else:
        for i, (name, value) in enumerate(top):
            y = 79 + i * 20
            s += txt(22, y, truncate(name, 14), 11, TEXT)
            s += rect(125, y - 10, 260, 8, GRID, 4)
            s += rect(125, y - 10, max(2, 260 * value / maximum), 8, colors[name], 4)
            s += txt(398, y, f"{100 * value / max(1, total_bytes):.1f}%", 10, MUTED, "400", "monospace")
    save_svg("languages.svg", s + svg_end())


def render_streak(days: list[dict]) -> None:
    """Generate streak.svg with current streak, longest streak, and active days."""
    current, longest, active = streaks(days)
    s = svg_start("COMMIT STREAK // FIELD RECORD", "Contribution consistency, calculated from the GitHub calendar", 490, 180)
    for x, label, value in [(28, "CURRENT", current), (190, "LONGEST", longest), (352, "ACTIVE DAYS", active)]:
        s += txt(x, 100, str(value), 34, TEXT, "700")
        s += txt(x, 123, label, 10, RED, "700", "monospace")
    s += txt(28, 155, "A day counts when GitHub records at least one contribution.", 10, MUTED)
    save_svg("streak.svg", s + svg_end())


def render_mix(user: dict) -> None:
    """Generate chart-donut.svg showing contribution category breakdown."""
    c = user["contributionsCollection"]
    values = [
        ("Commits", c["totalCommitContributions"], "#E01B24"),
        ("Pull requests", c["totalPullRequestContributions"], "#F97316"),
        ("Issues", c["totalIssueContributions"], "#EAB308"),
        ("Repositories", c["totalRepositoryContributions"], "#8B5CF6"),
    ]
    raw_total = sum(v for _, v, _ in values)
    denom = raw_total or 1
    cx, cy, radius, circumference = 105, 108, 52, 2 * 3.141592653589793 * 52
    offset = 0.0
    s = svg_start("CONTRIBUTION MIX", "Contribution categories from the current GitHub contribution year", 490, 205)
    if raw_total == 0:
        s += f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="none" stroke="{GRID}" stroke-width="15"/>'
    else:
        for _, value, color in values:
            length = circumference * value / denom
            s += (
                f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="none" stroke="{color}" '
                f'stroke-width="15" stroke-dasharray="{length:.2f} {circumference - length:.2f}" '
                f'stroke-dashoffset="{-offset:.2f}" transform="rotate(-90 {cx} {cy})"/>'
            )
            offset += length
    s += txt(79, 112, f"{raw_total}", 17, TEXT, "700")
    for i, (label, value, color) in enumerate(values):
        y = 77 + i * 27
        s += rect(210, y - 10, 9, 9, color, 2)
        s += txt(229, y, label, 11)
        s += txt(412, y, f"{value:,} ({100 * value / denom:.1f}%)", 10, MUTED, "400", "monospace")
    save_svg("chart-donut.svg", s + svg_end())


def trailing_months(days: list[dict]) -> list[tuple[str, int]]:
    """Return trailing 12 months as [(label, count), ...]."""
    now = datetime.now(timezone.utc).date()
    months = []
    for offset in range(11, -1, -1):
        year, month = now.year, now.month - offset
        while month <= 0:
            year -= 1
            month += 12
        months.append((year, month))
    counts: Counter[tuple[int, int]] = Counter()
    for item in days:
        d = date.fromisoformat(item["date"])
        counts[(d.year, d.month)] += int(item["contributionCount"])
    return [(date(y, m, 1).strftime("%b %Y"), counts[(y, m)]) for y, m in months]


def render_monthly(days: list[dict]) -> None:
    """Generate chart-area.svg showing trailing 12-month contribution volume."""
    monthly = trailing_months(days)
    vals = [v for _, v in monthly]
    maximum = max(vals, default=1) or 1
    s = svg_start("VOLUME ANALYSIS // MONTHLY", "Contributions per month • trailing 12 months", 700, 220)
    points = []
    for i, (label, value) in enumerate(monthly):
        x = 35 + i * 56
        y = 174 - (value / maximum) * 100
        points.append(f"{x},{y:.1f}")
        s += txt(x - 12, 195, label[:3].upper(), 9, MUTED, "400", "monospace")
        s += txt(x - 8, y - 8, value, 9, TEXT, "700", "monospace")
    if points:
        last_x = 35 + (len(points) - 1) * 56
        s += f'<polyline points="{" ".join(points)}" fill="none" stroke="{RED}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>'
        for point in points:
            px, py = point.split(",")
            s += f'<circle cx="{px}" cy="{py}" r="3.5" fill="{RED}"/>'
        s += f'<path d="M {points[0]} L {" L ".join(points[1:])} L {last_x},180 L 35,180 Z" fill="{RED}" opacity="0.12"/>'
    save_svg("chart-area.svg", s + svg_end())


def weekday_totals(days: list[dict]) -> list[tuple[str, int]]:
    """Return contribution counts by weekday (Sun..Sat)."""
    totals: Counter[int] = Counter()
    for d in days:
        totals[int(d["weekday"])] += int(d["contributionCount"])
    labels = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    return [(label, totals[i]) for i, label in enumerate(labels)]


def render_weekdays(days: list[dict]) -> None:
    """Generate chart-bars.svg showing contribution distribution by weekday."""
    rows = weekday_totals(days)
    maximum = max((v for _, v in rows), default=1) or 1
    s = svg_start("WEEKDAY RHYTHM", "Contribution distribution by day of week", 490, 205)
    for i, (label, value) in enumerate(rows):
        y = 77 + i * 17
        s += txt(22, y, label, 10, TEXT)
        s += rect(75, y - 9, 315, 7, GRID, 3)
        s += rect(75, y - 9, 315 * value / maximum, 7, RED, 3)
        s += txt(405, y, value, 9, MUTED, "400", "monospace")
    save_svg("chart-bars.svg", s + svg_end())


def render_heatmap(days: list[dict]) -> None:
    """Generate heatmap.svg showing the 52-week contribution calendar."""
    rows = sorted(days, key=lambda x: x["date"])[-371:]
    maxv = max((d["contributionCount"] for d in rows), default=1) or 1
    s = svg_start("CONTRIBUTION SPATTER // 52 WEEKS", "Daily contribution intensity • GitHub contribution calendar", 900, 150)
    for i, d in enumerate(rows):
        col, row = divmod(i, 7)
        value = d["contributionCount"]
        color = (
            "#17171B"
            if value == 0
            else (
                "#641015"
                if value / maxv < 0.25
                else "#A3161D"
                if value / maxv < 0.5
                else "#D21E27"
                if value / maxv < 0.8
                else RED
            )
        )
        s += rect(20 + col * 16, 63 + row * 11, 10, 8, color, 2)
    s += txt(20, 143, "LESS", 8, MUTED, "700", "monospace")
    for i, color in enumerate(["#17171B", "#641015", "#A3161D", "#D21E27", RED]):
        s += rect(55 + i * 14, 133, 10, 8, color, 2)
    s += txt(135, 143, "MORE", 8, MUTED, "700", "monospace")
    save_svg("heatmap.svg", s + svg_end())


def render_repos(repos: list[dict]) -> None:
    """Generate repos.svg listing top public non-fork repositories."""
    top = sorted(repos, key=lambda r: (r["stargazerCount"], r["forkCount"]), reverse=True)[:5]
    s = svg_start("TOP REPOSITORIES // EVIDENCE", "Ranked by stars, then forks • public non-fork repositories", 700, 205)
    if not top:
        s += txt(22, 105, "No public non-fork repositories found.", 11, MUTED)
    else:
        for i, repo in enumerate(top):
            y = 78 + i * 25
            s += txt(22, y, f"0{i + 1}", 10, RED, "700", "monospace")
            s += txt(55, y, truncate(repo["name"], 38), 11, TEXT, "700")
            lang = (repo.get("primaryLanguage") or {}).get("name") or "—"
            s += txt(390, y, truncate(lang, 18), 9, MUTED)
            s += txt(545, y, f"★ {repo['stargazerCount']}   ⑂ {repo['forkCount']}", 10, TEXT, "400", "monospace")
    save_svg("repos.svg", s + svg_end())


def fetch_upstream(login: str, token: str) -> list[tuple[str, dict]]:
    """Fetch public upstream pull requests authored by login via paginated search."""
    grouped: dict[str, dict] = defaultdict(lambda: {"merged": 0, "open": 0, "closed": 0, "stars": 0})
    cursor = None
    try:
        for _ in range(MAX_UPSTREAM_PAGES):
            data = graphql(UPSTREAM_QUERY, {"q": f"author:{login} is:pr", "cursor": cursor}, token=token)
            search = data.get("search") or {}
            edges = search.get("edges") or []
            for edge in edges:
                node = (edge or {}).get("node") or {}
                repo = node.get("repository") or {}
                name = repo.get("nameWithOwner")
                if not name:
                    continue
                state = (node.get("state") or "CLOSED").lower()
                bucket = grouped[name]
                bucket["stars"] = repo.get("stargazerCount") or 0
                if node.get("mergedAt"):
                    bucket["merged"] += 1
                elif state == "open":
                    bucket["open"] += 1
                else:
                    bucket["closed"] += 1
            page_info = search.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                break
            cursor = page_info.get("endCursor")
            if not cursor:
                break
    except Exception as exc:
        print(f"WARNING: upstream PR search unavailable: {exc}", file=sys.stderr)
        return []
    return sorted(grouped.items(), key=lambda item: (item[1]["merged"], item[1]["stars"]), reverse=True)[:6]


def render_upstream(items: list[tuple[str, dict]]) -> None:
    """Generate upstream.svg showing public upstream pull request activity."""
    s = svg_start("UPSTREAM CONTRIBUTIONS // FIELD WORK", "Public pull requests authored by this account • top repositories", 700, 205)
    if not items:
        s += txt(22, 91, "No public upstream pull requests were returned by GitHub search.", 12, TEXT)
        s += txt(22, 116, "This is a data result, not an assumed zero for private activity.", 10, MUTED)
    else:
        s += txt(22, 61, "PROJECT", 9, RED, "700", "monospace")
        s += txt(445, 61, "MERGED", 9, RED, "700", "monospace")
        s += txt(525, 61, "OPEN", 9, RED, "700", "monospace")
        s += txt(585, 61, "CLOSED", 9, RED, "700", "monospace")
        for i, (name, counts) in enumerate(items):
            y = 87 + i * 21
            s += txt(22, y, truncate(name, 48), 10, TEXT)
            s += txt(455, y, counts["merged"], 10, TEXT, "700", "monospace")
            s += txt(535, y, counts["open"], 10, TEXT, "400", "monospace")
            s += txt(595, y, counts["closed"], 10, TEXT, "400", "monospace")
    save_svg("upstream.svg", s + svg_end())


def render_quote() -> None:
    """Generate quote.svg with the engineering principle banner."""
    s = svg_start("THE CODE // DAILY PRINCIPLE", "A note from the engineering archive", 900, 120)
    s += txt(25, 76, "RESEARCH.  ENGINEER.  EVALUATE.  EVOLVE.", 23, TEXT, "700", "monospace")
    save_svg("quote.svg", s + svg_end())


def render_activity_timeline(days: list[dict]) -> None:
    """Generate activity-timeline.svg showing trailing 30-day contribution velocity."""
    recent = sorted(days, key=lambda x: x["date"])[-30:]
    width, height = 900, 230
    left, right, top, bottom = 52, 876, 72, 190
    chart_w = right - left
    chart_h = bottom - top

    s = svg_start("ACTIVITY TIMELINE // COMMITS OVER TIME", "Daily contribution velocity • trailing 30 days", width, height)
    if not recent:
        s += txt(22, 115, "No daily contribution data available.", 11, MUTED)
        save_svg("activity-timeline.svg", s + svg_end())
        return

    vals = [int(d["contributionCount"]) for d in recent]
    maximum = max(vals, default=1) or 1

    # Horizontal reference gridlines
    for frac in (0.0, 0.5, 1.0):
        gy = bottom - frac * chart_h
        label = int(round(frac * maximum))
        s += f'<line x1="{left}" y1="{gy:.1f}" x2="{right}" y2="{gy:.1f}" stroke="{GRID}" stroke-width="1" stroke-dasharray="3 3"/>'
        s += txt(18, gy + 3, label, 9, MUTED, "400", "monospace")

    step = chart_w / max(1, len(recent) - 1)
    points: list[tuple[float, float, int, str]] = []
    for i, item in enumerate(recent):
        px = left + i * step
        val = int(item["contributionCount"])
        py = bottom - (val / maximum) * chart_h
        points.append((px, py, val, item["date"]))

    poly = " ".join(f"{px:.1f},{py:.1f}" for px, py, _, _ in points)
    area_path = f"M {points[0][0]:.1f},{points[0][1]:.1f} " + " ".join(
        f"L {px:.1f},{py:.1f}" for px, py, _, _ in points[1:]
    ) + f" L {points[-1][0]:.1f},{bottom} L {points[0][0]:.1f},{bottom} Z"

    s += f'<path d="{area_path}" fill="{RED}" opacity="0.16"/>'
    s += f'<polyline points="{poly}" fill="none" stroke="{RED}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>'

    for i, (px, py, val, raw_date) in enumerate(points):
        dot_color = "#FF4C4C" if val > 0 else GRID
        radius = "3.5" if val > 0 else "2.2"
        s += f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{radius}" fill="{dot_color}"/>'
        if i % 5 == 0 or i == len(points) - 1:
            short_date = date.fromisoformat(raw_date).strftime("%b %d").upper()
            s += txt(px - 16, 210, short_date, 8, MUTED, "400", "monospace")

    save_svg("activity-timeline.svg", s + svg_end())


def build_readme_tables(user: dict, days: list[dict], repos: list[dict]) -> str:
    """Build the Markdown tables block for README.md from real GitHub data."""
    c = user["contributionsCollection"]
    public_count = (user.get("allPublicRepos") or {}).get("totalCount", user["repositories"]["totalCount"])
    source_count = user["repositories"]["totalCount"]
    forked_count = (user.get("forkedRepos") or {}).get("totalCount", max(0, public_count - source_count))
    stars = sum(r.get("stargazerCount", 0) for r in repos)
    followers = user["followers"]["totalCount"]

    monthly_rows = "\n".join(f"| {label} | {count:,} |" for label, count in trailing_months(days))
    weekday_rows = "\n".join(f"| {label} | {count:,} |" for label, count in weekday_totals(days))

    top_langs, _, total_bytes = compute_languages(repos)
    if top_langs:
        lang_rows = "\n".join(f"| {name} | {100 * value / max(1, total_bytes):.1f}% |" for name, value in top_langs)
    else:
        lang_rows = "| No language data | — |"

    return f"""**Profile:** `{user["login"]}` · **Source:** GitHub GraphQL API

#### Repositories

| Metric | Count |
| :-- | --: |
| Public repositories | {public_count:,} |
| Source repositories | {source_count:,} |
| Forked repositories | {forked_count:,} |
| Stars earned | {stars:,} |
| Followers | {followers:,} |

#### Contributions per month

| Month | Contributions |
| :-- | --: |
{monthly_rows}

#### Contributions by weekday

| Day | Contributions |
| :-- | --: |
{weekday_rows}

#### Contribution mix

| Type | Count |
| :-- | --: |
| Commits | {c["totalCommitContributions"]:,} |
| Pull Requests | {c["totalPullRequestContributions"]:,} |
| Issues | {c["totalIssueContributions"]:,} |
| Repositories created | {c["totalRepositoryContributions"]:,} |

#### Languages

| Language | Distribution |
| :-- | --: |
{lang_rows}

{PROJECTS_TABLE}"""


def update_readme_tables(user: dict, days: list[dict], repos: list[dict]) -> bool:
    """Update the DATA-TABLES section in README.md if markers are present."""
    if not README_PATH.exists():
        return False
    content = README_PATH.read_text(encoding="utf-8")
    pattern = re.compile(
        r"(<!-- DATA-TABLES:START -->).*?(<!-- DATA-TABLES:END -->)",
        re.DOTALL,
    )
    if not pattern.search(content):
        return False
    block = build_readme_tables(user, days, repos)
    updated = pattern.sub(rf"\1\n\n{block}\n\n\2", content, count=1)
    if updated != content:
        README_PATH.write_text(updated, encoding="utf-8")
        return True
    return False


def main() -> int:
    """Run the forensic profile generator end to end."""
    try:
        token = get_token()
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    user, repos = fetch_profile_and_repos(OWNER, token)
    days = contribution_days(user)
    current_streak, longest_streak, active_days = streaks(days)

    render_rule()
    render_dossier(user, days, repos)
    render_languages(repos)
    render_streak(days)
    render_mix(user)
    render_monthly(days)
    render_weekdays(days)
    render_heatmap(days)
    render_repos(repos)
    upstream = fetch_upstream(OWNER, token)
    render_upstream(upstream)
    render_quote()
    render_activity_timeline(days)

    c = user["contributionsCollection"]
    top_langs, _, total_bytes = compute_languages(repos)
    public_count = (user.get("allPublicRepos") or {}).get("totalCount", user["repositories"]["totalCount"])
    source_count = user["repositories"]["totalCount"]
    forked_count = (user.get("forkedRepos") or {}).get("totalCount", max(0, public_count - source_count))

    summary = {
        "login": user["login"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "contributions": c["contributionCalendar"]["totalContributions"],
        "public_repositories": public_count,
        "source_repositories": source_count,
        "forked_repositories": forked_count,
        "stars_earned": sum(r.get("stargazerCount", 0) for r in repos),
        "forks_of_work": sum(r.get("forkCount", 0) for r in repos),
        "followers": user["followers"]["totalCount"],
        "current_streak_days": current_streak,
        "longest_streak_days": longest_streak,
        "active_days": active_days,
        "contribution_mix": {
            "commits": c["totalCommitContributions"],
            "pull_requests": c["totalPullRequestContributions"],
            "issues": c["totalIssueContributions"],
            "repositories_created": c["totalRepositoryContributions"],
        },
        "top_languages": [
            {"name": name, "bytes": value, "percent": round(100 * value / max(1, total_bytes), 2)}
            for name, value in top_langs
        ],
    }
    DATA_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    update_readme_tables(user, days, repos)
    print(f"Generated {len(list(CARDS.glob('*.svg')))} SVG cards for @{OWNER}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
