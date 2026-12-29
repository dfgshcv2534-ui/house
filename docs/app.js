"use strict";

const DAY = 86400000;
const NEW_DAYS = 7;
const SOON_DAYS = 7;
const TARGETS = ["청년", "대학생", "신혼·신생아", "고령자", "다자녀", "한부모", "장애인", "예술인", "창업인"];
const SCHEDULE_STEPS = [
  ["notice", "모집공고"],
  ["special_start", "특별공급 접수", "special_end"],
  ["rank1_start", "1순위 접수", "rank1_end"],
  ["rank2_start", "2순위 접수", "rank2_end"],
  ["start", "청약 접수", "end"],
  ["winner", "당첨자 발표"],
  ["contract_start", "계약", "contract_end"],
];

const TABS = ["분양", "임대", "특수형", "전체"];
const CAT_CLASS = { "분양": "sale", "임대": "rent", "특수형": "special" };
// 특수형 유형별 특징: [카드에 보이는 한 줄, 상세 화면 설명]
const KIND_NOTES = {
  "토지임대부 분양": ["건물만 분양 · 땅은 임대료 별도",
    "건물만 소유하고 토지는 공공에 임대료를 내며 사용해요. 분양가가 크게 낮은 대신 매달 토지 임대료가 있고, 전매 제한·거주 의무·되팔 때 공공 환매 조건을 꼭 확인하세요."],
  "분양전환 임대": ["임대로 살다가 분양 전환",
    "정해진 기간(보통 5년·10년) 임대로 거주한 뒤 우선 분양받을 수 있어요. 전환 시점의 분양가 산정 방식(감정가 기준 등)과 임대 기간 중 보증금·임대료를 함께 비교하세요."],
  "지분적립형 분양": ["지분 일부만 사고 나중에 늘려가요",
    "처음에는 집 지분의 일부(예: 10~25%)만 사고, 20~30년에 걸쳐 나머지 지분을 나눠 사요. 남은 공공 지분에는 임대료를 내요."],
  "나눔형(이익공유)": ["싸게 사고, 팔 때 차익을 나눠요",
    "시세보다 낮은 가격에 분양받는 대신, 의무 거주 후 공공에 되팔 때 시세 차익의 일부를 공공과 나눠요."],
};
const kindClass = (n) => CAT_CLASS[n.cat] || "rent";

const state = {
  tab: "분양", sector: "", region: "서울", q: "", kind: "", gu: "", sort: "deadline",
  statuses: new Set(["open", "upcoming", "check"]), fav: false, plans: false, targets: new Set(),
  view: "list", stat: "", open: null, site: null, compareSort: "", compareOpen: false,
};
let notices = [];
let meta = {};
let favs = loadFavs();
const $ = (s) => document.querySelector(s);

/* ---------- 날짜 ---------- */
function kstToday() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Seoul" }).format(new Date());
}
const TODAY = kstToday();
function diffDays(a, b) { return Math.round((Date.parse(a) - Date.parse(b)) / DAY); }
function addDays(iso, n) { return new Date(Date.parse(iso) + n * DAY).toISOString().slice(0, 10); }
function fmtDate(iso, withDow = true) {
  if (!iso) return "";
  const d = new Date(iso + "T00:00:00");
  const yy = iso.slice(0, 4) !== TODAY.slice(0, 4) ? `${iso.slice(2, 4)}.` : "";
  const s = `${yy}${d.getMonth() + 1}.${d.getDate()}`;
  return withDow ? `${s}(${"일월화수목금토"[d.getDay()]})` : s;
}
function fmtTel(tel) { // '16003456' → '1600-3456', '0261115300' → '02-6111-5300'
  return /^1[568]\d{6}$/.test(tel) ? tel.replace(/(\d{4})(\d{4})/, "$1-$2")
    : /^0\d{8,10}$/.test(tel) ? tel.replace(/^(02|0\d{2})(\d{3,4})(\d{4})$/, "$1-$2-$3") : tel;
}
function fmtRange(a, b) {
  if (!a) return b ? `~ ${fmtDate(b)}` : "";
  if (!b || a === b) return fmtDate(a);
  return `${fmtDate(a)} ~ ${fmtDate(b)}`;
}
function fmtMonth(ym) { if (!ym) return ""; const [y, m] = ym.split("-"); return `${y}년 ${Number(m)}월`; }

/* ---------- 상태 ---------- */
function statusOf(n) {
  const d = n.dates || {};
  const s = d.start, e = d.end, hint = n.statusHint || "";
  if (s && TODAY < s) {
    const dd = diffDays(s, TODAY);
    return { key: "upcoming", label: dd === 1 ? "내일 접수 시작" : `접수 D-${dd}`, sortKey: s };
  }
  if ((e && TODAY > e) || /마감|종료/.test(hint)) {
    if (d.winner && TODAY <= d.winner) return { key: "closed", label: `발표 ${fmtDate(d.winner, false)}`, sortKey: "9" + d.winner };
    return { key: "closed", label: "마감", sortKey: "99" + (e || d.notice || "") };
  }
  if (e) {
    if (!s && /공고중|접수예정/.test(hint)) return { key: "upcoming", label: hint, sortKey: e };
    const dd = diffDays(e, TODAY);
    return { key: "open", label: dd === 0 ? "오늘 마감" : `마감 D-${dd}`, sortKey: e };
  }
  if (n.rolling && s) return { key: "open", label: "상시 접수", sortKey: "4" + s };
  return { key: "check", label: "일정 확인", sortKey: "5" + (d.notice || "") };
}
const isNew = (n) => n.firstSeen && diffDays(TODAY, n.firstSeen) < NEW_DAYS;

/* ---------- 표시 형식 ---------- */
function money(man) {
  if (man == null) return "";
  if (man >= 10000) {
    const eok = Math.floor(man / 10000), rest = man % 10000;
    return rest ? `${eok}억 ${rest.toLocaleString()}만` : `${eok}억`;
  }
  return `${man.toLocaleString()}만`;
}
function moneyShort(man) {
  if (man == null) return "";
  return man >= 10000 ? `${(man / 10000).toFixed(man % 10000 ? 1 : 0).replace(/\.0$/, "")}억` : `${man.toLocaleString()}만`;
}
// 평당가: 공급면적 기준. 공급면적이 없으면(무순위·오피스텔 등) 전용면적 기준으로 계산하고 표에 그렇게 적는다
function perPyeong(m) {
  const area = m.area || m.excl;
  if (!m.price || !area) return null;
  return Math.round(m.price / (area / 3.3058));
}
function avgPerPyeong(n) {
  const v = (n.models || []).map(perPyeong).filter(Boolean);
  return v.length ? Math.round(v.reduce((a, b) => a + b, 0) / v.length) : null;
}
// 임대 보증금(만원)·월 임대료(원) → '보증금 1,520만 · 월 18만'
const won = (v) => v >= 10000 ? `${(v / 10000).toFixed(1).replace(/\.0$/, "")}만` : `${v.toLocaleString()}원`;
function rentText(n) {
  const r = n.rent;
  if (!r || (!r.deposit && !r.monthly)) return "";
  const parts = [];
  if (r.deposit) parts.push(`보증금 ${money(r.deposit)}`);
  if (r.monthly) parts.push(`월 ${won(r.monthly)}`);
  return parts.join(" · ");
}
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function safeUrl(u) { return /^https?:\/\//.test(u || "") ? u : null; }

/* ---------- 관심 공고 (이 브라우저에만 저장) ---------- */
function loadFavs() {
  try { return new Set(JSON.parse(localStorage.getItem("favs") || "[]")); } catch { return new Set(); }
}
function toggleFav(id) {
  favs.has(id) ? favs.delete(id) : favs.add(id);
  try { localStorage.setItem("favs", JSON.stringify([...favs])); } catch { /* 저장 불가해도 화면은 동작 */ }
}

/* ---------- 필터 ---------- */
function inTab(n) { return state.tab === "전체" || n.cat === state.tab; }
const regionOf = (n) => n.region || "서울";
const inRegion = (n) => !state.region || regionOf(n) === state.region;
// 한 공고에 단지가 여러 곳이면 시·군·구도 여러 개 (서울공릉 + 서울양원 → 노원구, 중랑구)
const gusOf = (n) => n.gus?.length ? n.gus : n.gu ? [n.gu] : [];
const placeKeys = (n) => gusOf(n).map((g) => `${regionOf(n)}|${g}`);
const guText = (n) => { const g = gusOf(n); return g.length > 3 ? `${g[0]} 등 ${g.length}개 ${{ "서울": "구", "인천": "구·군" }[regionOf(n)] || "시·군"}` : g.join("·"); };
const sectorOf = (n) => n.sector || "공공";

// 단지가 여러 곳인 공고(SH 행복주택 44곳 등)는 단지를 하나 골라 그 단지의 타입·평면도·위치만 본다
const manySites = (n) => (n.sites?.length > 1 ? n.sites : []);
const siteByName = (n, name) => (n.sites || []).find((x) => x.name === name);
function ofSite(n, list, site) {
  if (!site || !manySites(n).length) return list;
  const own = list.filter((x) => x.site === site);
  const shared = list.filter((x) => !x.site);
  return own.length || shared.length ? [...own, ...shared] : [];
}
const siteModels = (n, site) => ofSite(n, n.models || [], site);
const sitePlans = (n, site) => ofSite(n, plansOf(n), site);
const siteMatches = (n, x) => (!state.gu || state.gu === `${regionOf(n)}|${x.gu}`)
  && (!state.q || state.q.toLowerCase().split(/\s+/).every((w) => `${x.name} ${x.gu || ""} ${x.address || ""}`.toLowerCase().includes(w)));
// 처음 보여 줄 단지: 지금 거른 구·검색어에 맞는 곳 가운데 평면도가 있는 단지
function firstSite(n) {
  const sites = manySites(n);
  if (!sites.length) return null;
  const near = sites.filter((x) => siteMatches(n, x));
  const pool = near.length ? near : sites;
  return (pool.find((x) => plansOf(n).some((p) => p.site === x.name)) || pool[0]).name;
}
function matches(n, { ignoreStatus = false } = {}) {
  if (!inTab(n)) return false;
  if (state.sector && sectorOf(n) !== state.sector) return false;
  if (!inRegion(n)) return false;
  if (state.kind && n.kind !== state.kind) return false;
  if (state.gu && !placeKeys(n).includes(state.gu)) return false;
  if (state.fav && !favs.has(n.id)) return false;
  if (state.plans && !plansOf(n).length) return false;
  if (state.targets.size && !(n.targets || []).some((t) => state.targets.has(t))) return false;
  if (state.q) {
    const hay = [n.name, n.address, ...gusOf(n), ...(n.sites || []).flatMap((s) => [s.name, s.address]), n.kind, n.supplier, n.builder]
      .join(" ").toLowerCase();
    if (!state.q.toLowerCase().split(/\s+/).every((w) => hay.includes(w))) return false;
  }
  if (!ignoreStatus) {
    const st = statusOf(n);
    if (state.stat === "soon") return st.key === "open" && diffDays(n.dates.end, TODAY) <= SOON_DAYS;
    if (state.stat === "new") return isNew(n);
    if (state.stat) return st.key === state.stat;
    if (!state.statuses.has(st.key)) return false;
  }
  return true;
}
function sorted(list) {
  const by = {
    deadline: (a, b) => statusOf(a).sortKey.localeCompare(statusOf(b).sortKey),
    recent: (a, b) => (b.dates?.notice || "").localeCompare(a.dates?.notice || ""),
    price: (a, b) => (a.priceMin ?? 1e12) - (b.priceMin ?? 1e12),
  }[state.sort];
  const rank = { open: 0, upcoming: 1, check: 2, closed: 3 };
  return [...list].sort((a, b) => state.sort === "deadline"
    ? rank[statusOf(a).key] - rank[statusOf(b).key] || by(a, b)
    : by(a, b));
}

/* ---------- 렌더링 ---------- */
function renderHeader() {
  $("#updated").textContent = meta.updatedAt
    ? `${meta.updatedAt.slice(5, 10).replace("-", ".")} ${meta.updatedAt.slice(11, 16)} 업데이트 · 매일 아침·저녁`
    : "첫 업데이트를 기다리는 중";
  // 오늘 실패해서 실제로 지난 데이터를 보여주는 출처만 안내 (한 번도 연결된 적 없는 출처는 조용히)
  const bad = Object.entries(meta.sources || {}).filter(([k, s]) => !s.ok && notices.some((n) => n.source === k && n.stale));
  const alert = $("#sourceAlert");
  if (bad.length) {
    alert.hidden = false;
    alert.textContent = `${bad.map(([k]) => k).join(", ")} 정보를 오늘 새로 받지 못해 지난 데이터를 보여주고 있어요.`;
  } else alert.hidden = true;
  for (const el of document.querySelectorAll("[data-count]")) {
    const t = el.dataset.count;
    const c = notices.filter((n) => (t === "전체" || n.cat === t) && (!state.sector || sectorOf(n) === state.sector) && inRegion(n)
      && statusOf(n).key !== "closed").length;
    el.textContent = c || "";
  }
  for (const b of document.querySelectorAll(".tabs button")) b.setAttribute("aria-selected", b.dataset.tab === state.tab);
  $("#tabNote").hidden = state.tab !== "특수형";
}

function renderStats() {
  const base = notices.filter((n) => matches(n, { ignoreStatus: true }));
  const items = [
    ["open", "접수중", base.filter((n) => statusOf(n).key === "open").length],
    ["soon", `${SOON_DAYS}일 안에 마감`, base.filter((n) => statusOf(n).key === "open" && diffDays(n.dates.end, TODAY) <= SOON_DAYS).length],
    ["upcoming", "접수 예정", base.filter((n) => statusOf(n).key === "upcoming").length],
    ["new", `새 공고 (${NEW_DAYS}일)`, base.filter(isNew).length],
  ];
  $("#stats").innerHTML = items.map(([k, label, c]) =>
    `<button class="stat${state.stat === k ? " on" : ""}" data-k="${k}" aria-pressed="${state.stat === k}"><b>${c}</b><span>${label}</span></button>`).join("");
}

function renderFilterOptions() {
  const inT = notices.filter(inTab);
  const kinds = [...new Set(inT.map((n) => n.kind).filter(Boolean))].sort((a, b) => a.localeCompare(b, "ko"));
  if (state.kind && !kinds.includes(state.kind)) state.kind = "";
  $("#kind").innerHTML = `<option value="">모든 유형</option>` + kinds.map((k) => `<option${k === state.kind ? " selected" : ""}>${esc(k)}</option>`).join("");
  // 시·군·구: 고른 지역 안에서만. 수도권 전체일 땐 '경기 성남시'처럼 지역을 붙인다 (서울·인천 모두 '중구'가 있어서 값은 '지역|시군구')
  const places = [...new Set(notices.filter(inRegion).flatMap(placeKeys))]
    .sort((a, b) => a.localeCompare(b, "ko"));
  if (state.gu && !places.includes(state.gu)) state.gu = "";
  const allLabel = state.region ? `${state.region} 전체` : "수도권 전체";
  $("#gu").innerHTML = `<option value="">${allLabel}</option>` + places.map((k) => {
    const [r, g] = k.split("|");
    return `<option value="${esc(k)}"${k === state.gu ? " selected" : ""}>${esc(state.region ? g : `${r} ${g}`)}</option>`;
  }).join("");
  $("#sort").value = state.sort;
  const targets = TARGETS.filter((t) => inT.some((n) => (n.targets || []).includes(t)));
  $("#targetChips").innerHTML = targets.length
    ? targets.map((t) => `<button data-target="${esc(t)}" aria-pressed="${state.targets.has(t)}">${esc(t)}</button>`).join("")
    : "";
  for (const b of document.querySelectorAll("#statusChips [data-status]")) b.setAttribute("aria-pressed", state.statuses.has(b.dataset.status));
  $("#statusChips [data-fav]").setAttribute("aria-pressed", state.fav);
  $("#statusChips [data-has-plans]").setAttribute("aria-pressed", state.plans);
  for (const b of document.querySelectorAll(".seg [data-view]")) b.setAttribute("aria-selected", b.dataset.view === state.view);
  for (const b of document.querySelectorAll("#sectorSeg button")) b.setAttribute("aria-selected", b.dataset.sector === state.sector);
  for (const b of document.querySelectorAll("#regionSeg button")) b.setAttribute("aria-selected", b.dataset.region === state.region);
}

// 카드 한 줄: 단지가 많으면 '강일리버파크11단지 외 43곳'. 구나 이름으로 거르고 있으면 거기에 맞는 단지부터
function sitesText(n) {
  const near = n.sites.filter((x) => siteMatches(n, x));
  const names = [...near, ...n.sites.filter((x) => !near.includes(x))].map((x) => x.name).filter(Boolean);
  const show = state.gu || state.q ? Math.min(Math.max(near.length, 1), 3) : names.length > 3 ? 1 : names.length;
  return names.slice(0, show).join(", ") + (names.length > show ? ` 외 ${names.length - show}곳` : "");
}

function cardHTML(n) {
  const st = statusOf(n);
  const d = n.dates || {};
  const facts = [];
  if (d.start || d.end) facts.push(["접수", fmtRange(d.start, d.end)]);
  else if (d.notice) facts.push(["공고", fmtDate(d.notice)]);
  if (d.winner) facts.push(["발표", fmtDate(d.winner)]);
  if (n.units) facts.push([{ "단지": "단지", "모집": "모집" }[n.unitsBasis] || "공급", `${n.units.toLocaleString()}세대`]);
  if (n.moveIn) facts.push(["입주", fmtMonth(n.moveIn)]);
  let price = "";
  if (n.priceMin) {
    const pp = avgPerPyeong(n);
    price = `<p class="price">${moneyShort(n.priceMin)}${n.priceMax !== n.priceMin ? ` ~ ${moneyShort(n.priceMax)}` : ""}${pp ? `<small>평당 약 ${money(pp)}</small>` : ""}</p>`;
  } else if (rentText(n)) {
    price = `<p class="price">${esc(rentText(n))}<small>최소 기준</small></p>`;
  }
  const tags = [...(n.targets || []), ...(n.tags || []).slice(0, 3)];
  const place = [regionOf(n) !== "서울" || !state.region ? regionOf(n) : "", guText(n)].filter(Boolean).join(" ");
  const rest = n.sites?.length ? sitesText(n)
    : n.address ? n.address.replace(/^(서울|경기|인천)\S*\s*/, "").replace(n.gu || "", "").trim() : "";
  const where = [place, rest].filter(Boolean).join(" · ");
  return `<article class="card ${st.key}" data-id="${esc(n.id)}" tabindex="0" role="button" aria-label="${esc(n.name)} 자세히 보기">
    <div class="card-top">
      <span class="badge ${st.key}">${esc(st.label)}</span>
      <span class="kind ${kindClass(n)}">${esc(n.kind)}</span>
      <span class="sector ${sectorOf(n) === "민간" ? "pvt" : "pub"}">${sectorOf(n)}</span>
      ${isNew(n) ? `<span class="newtag">NEW</span>` : ""}
      <span class="src">${esc(n.source)}</span>
    </div>
    <button class="star" data-star="${esc(n.id)}" aria-pressed="${favs.has(n.id)}" aria-label="관심 공고">${favs.has(n.id) ? "★" : "☆"}</button>
    <h3>${esc(n.name)}</h3>
    ${where ? `<p class="where">${esc(where)}</p>` : ""}
    ${KIND_NOTES[n.kind] ? `<p class="kind-note">${KIND_NOTES[n.kind][0]}</p>` : ""}
    ${price}
    <dl class="facts">${facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>
    ${tags.length || plansOf(n).length ? `<div class="mini-tags">${planBadge(n)}${tags.map((t) => `<span>${esc(t)}</span>`).join("")}</div>` : ""}
  </article>`;
}

function renderList(list) {
  const el = $("#list");
  if (!notices.length) {
    el.innerHTML = `<div class="empty"><b>아직 모은 공고가 없어요</b>매일 아침·저녁에 자동으로 업데이트돼요.</div>`;
    return;
  }
  el.innerHTML = list.length
    ? list.map(cardHTML).join("")
    : state.tab === "특수형" && !notices.some((n) => n.cat === "특수형")
      ? `<div class="empty"><b>지금 나온 특수형 공고가 없어요</b>새 공고가 올라오면 여기에 모아 드려요.</div>`
      : `<div class="empty"><b>조건에 맞는 공고가 없어요</b>필터를 줄이거나 ‘마감’도 포함해 보세요.</div>`;
}

function agendaEvents(list) {
  const evs = [];
  for (const n of list) {
    const d = n.dates || {};
    const push = (date, type, label) => { if (date && date >= TODAY) evs.push({ date, type, label, n }); };
    if (d.special_start) push(d.special_start, "start", "특공 접수");
    if (d.rank1_start) push(d.rank1_start, "start", "1순위");
    if (!d.special_start && !d.rank1_start) push(d.start, "start", "접수 시작");
    push(d.end, "end", "접수 마감");
    push(d.winner, "winner", "당첨 발표");
    push(d.contract_start, "contract", "계약");
  }
  return evs.sort((a, b) => a.date.localeCompare(b.date));
}

function renderAgenda(list) {
  const evs = agendaEvents(list).filter((e) => e.date <= addDays(TODAY, 90));
  const el = $("#agenda");
  if (!evs.length) {
    el.innerHTML = `<div class="empty"><b>앞으로 90일 안에 잡힌 일정이 없어요</b>일부 공고는 일정이 공고문 파일에만 있어요.</div>`;
    return;
  }
  const byDay = new Map();
  for (const e of evs) (byDay.get(e.date) || byDay.set(e.date, []).get(e.date)).push(e);
  el.innerHTML = [...byDay].map(([date, items]) => {
    const dd = diffDays(date, TODAY);
    return `<div class="day${dd === 0 ? " today" : ""}">
      <div class="day-date">${fmtDate(date)}<small>${dd === 0 ? "오늘" : `D-${dd}`}</small></div>
      <div>${items.map((e) => `<button class="ev" data-id="${esc(e.n.id)}"><span class="ev-type ${e.type}">${e.label}</span><span class="ev-name">${esc(e.n.name)}</span></button>`).join("")}</div>
    </div>`;
  }).join("");
}

function render() {
  renderHeader();
  renderFilterOptions();
  renderStats();
  const list = sorted(notices.filter((n) => matches(n)));
  $("#result").textContent = notices.length ? `${list.length}건` : "";
  $("#list").hidden = state.view !== "list";
  $("#agenda").hidden = state.view !== "agenda";
  if (state.view === "list") renderList(list);
  else renderAgenda(sorted(notices.filter((n) => matches(n, { ignoreStatus: true }))));
  writeHash();
}

/* ---------- 상세 ---------- */
function timelineHTML(n) {
  const d = n.dates || {};
  const steps = [];
  for (const [k, label, kEnd] of SCHEDULE_STEPS) {
    if (!d[k]) continue;
    if (k === "start" && (d.special_start || d.rank1_start)) continue; // 특공·순위 일정이 있으면 합계 기간은 생략
    if (k === "start" && n.steps?.length) { // 순위별로 나눠 받는 공고
      for (const x of n.steps) steps.push({ label: /접수|신청/.test(x.label) ? x.label : `${x.label} 접수`, a: x.start, b: x.end });
      continue;
    }
    if (k === "start" && n.rolling && !d.end) { steps.push({ label: "청약 접수", a: d.start, text: `${fmtDate(d.start)}부터 상시`, open: true }); continue; }
    const corrected = k === "notice" && d.start && d.notice > d.start; // 접수가 시작된 뒤에 고쳐 올린 공고
    steps.push({ label: corrected ? "정정공고" : label, a: d[k], b: kEnd ? d[kEnd] : null });
  }
  if (n.onCall) steps.push({ label: "계약", a: `${d.winner || d.end || "9"}~`, text: "순번이 오면 개별 안내", open: true });
  if (n.moveIn) steps.push({ label: "입주 예정", a: n.moveIn + "-01", text: fmtMonth(n.moveIn) });
  if (!steps.length) return "";
  steps.sort((x, y) => x.a.localeCompare(y.a));
  const nowIdx = steps.findIndex((s) => s.open || (s.b || s.a) >= TODAY);
  return `<ol class="timeline">${steps.map((s, i) => `<li class="${i < nowIdx || nowIdx < 0 ? "past" : i === nowIdx ? "now" : ""}">
      <span>${esc(s.label)}</span><time>${esc(s.text || fmtRange(s.a, s.b))}</time></li>`).join("")}</ol>`;
}

function modelsHTML(n, site) {
  const ms = siteModels(n, site);
  if (!ms.length) return "";
  const some = (k) => ms.some((m) => m[k]);
  const hasSpecial = some("special"), hasPrice = some("price"), hasPlan = some("plan"), hasRent = some("deposit") || some("monthly");
  const hasTarget = some("target"), hasExcl = some("excl"), hasUnits = ms.some((m) => m.units != null);
  const tuck = hasTarget && hasExcl; // 칸이 많은 임대 표는 폰에서 월 임대료가 잘리지 않게 전용면적을 타입 아래에 적는다
  const cols = [tuck ? "타입·전용" : "타입", ...(hasTarget ? ["대상"] : []), ...(hasExcl && !tuck ? ["전용"] : []), ...(hasSpecial ? ["특공", "일반"] : hasUnits ? [n.unitsBasis === "모집" ? "모집" : "세대"] : []),
    ...(hasPrice ? ["최고가", "평당"] : []), ...(hasRent ? ["보증금", ...(some("monthly") ? ["월 임대료"] : [])] : [])];
  const typeCell = (m) => (m.plan
    ? `<button class="plan" data-plan="${esc(m.plan)}" aria-label="${esc(m.type || "")} 평면도 보기">${esc(m.type || "-")} <span aria-hidden="true">📐</span></button>`
    : esc(m.type || "-")) + (m.covers ? `<small class="covers">${esc(m.covers.join("·"))} 묶음</small>` : "");
  let last = null, head = null;
  const rows = ms.map((m) => {
    const title = !site && m.site && m.site !== head ? `<tr class="site"><th colspan="${cols.length}">${esc(m.site)}</th></tr>` : "";
    head = m.site || head;
    const again = last && last.type === m.type && last.site === m.site && m.units == null; // 같은 타입의 다른 대상(순위·소득 구간) 줄
    const sameExcl = again && (!m.excl || m.excl === last.excl);
    last = m;
    const size = sameExcl ? "" : m.excl ? `${m.excl}㎡` : "-";
    const cells = [(again ? "" : typeCell(m)) + (tuck && size && size !== "-" ? `<small class="size">${size}</small>` : ""),
      ...(hasTarget ? [esc(m.target || "")] : []), ...(hasExcl && !tuck ? [size] : []),
      ...(hasSpecial ? [m.special ?? "-"] : []), ...(hasSpecial || hasUnits ? [again ? "" : m.units ?? "-"] : []),
      ...(hasPrice ? [m.price ? money(m.price) : "-", perPyeong(m) ? moneyShort(perPyeong(m)) : "-"] : []),
      ...(hasRent ? [m.deposit ? money(m.deposit) : "-", ...(some("monthly") ? [m.monthly ? won(m.monthly) : "-"] : [])] : [])];
    return `${title}<tr${again ? ` class="again"` : ""}>${cells.map((c, i) => `<td${hasTarget && i === 1 ? ` class="txt"` : ""}>${c}</td>`).join("")}</tr>`;
  });
  return `<div class="table-scroll"><table class="models">
    <thead><tr>${cols.map((c) => `<th${c === "대상" ? ` class="txt"` : ""}>${c}</th>`).join("")}</tr></thead>
    <tbody>${rows.join("")}</tbody>
  </table></div>
  ${hasPlan ? `<p class="note">📐 표시가 있는 타입을 누르면 평면도가 크게 보여요.</p>` : ""}
  ${hasRent ? `<p class="note">임대료는 공급 대상·소득에 따라 달라요. 공고문에서 내 조건을 확인하세요.</p>` : ""}
  ${hasPrice ? `<p class="note">최고가 기준이에요. 평당가는 ${ms.every((m) => !m.price || m.area) ? "공급면적" : "공급면적(없으면 전용면적)"} 3.3㎡당 추정치예요.</p>` : ""}`;
}

/* ---------- 평면도 ---------- */
// n.plans: [{url, types, src, site?, label?('84A 확장형'), kind?('입체'·'도면'), page?, from?}] — 우리 사이트에 둔 그림은 plans/… 상대 주소
const plansOf = (n) => (n.plans || []).filter((p) => safeUrl(p.url) || /^plans\/[\w.-]+\.(?:webp|jpg)$/.test(p.url));
const REST = "기타", SHEETS = "도면·사진"; // 어느 타입인지 모르는 그림 / 타입 이름 없이 집 한두 채를 모집하는 공고의 도면
// 주택형 순서대로 묶기: [["84A", […]], …, ["기타", […]]]. 한 타입 안에서는 평면 → 입체 순
function planGroups(n, site) {
  const plans = sitePlans(n, site);
  const order = (list) => [...list].sort((a, b) => (a.kind === "입체") - (b.kind === "입체") || a.types.length - b.types.length);
  const groups = [...new Set(siteModels(n, site).map((m) => m.type).filter(Boolean))]
    .map((t) => [t, order(plans.filter((p) => p.types.includes(t)))]).filter(([, list]) => list.length);
  const rest = plans.filter((p) => !p.types.length);
  return rest.length ? [...groups, [rest.every((p) => p.kind === "도면") ? SHEETS : REST, rest]] : groups;
}
function planBadge(n) {
  const plans = plansOf(n);
  if (!plans.length) return "";
  const count = manySites(n).length ? manySites(n).filter((x) => plans.some((p) => p.site === x.name)).length : 0;
  const typed = count ? 0 : planGroups(n).filter(([t]) => t !== REST && t !== SHEETS).length;
  return `<span class="has-plan">📐 평면도${count ? ` ${count}곳` : typed ? ` ${typed}타입` : ""}</span>`;
}
const planName = (type, p) => p.label || ([REST, SHEETS].includes(type) ? "" : type);
const planTitle = (n, type, p) =>
  `${planName(type, p)} ${{ "입체": "입체 평면", "도면": "도면·사진" }[p.kind] || "평면도"}`.trim() + ` · ${p.site || n.name}`;
const planImg = (p, alt, lazy) => `<img src="${esc(p.url)}" alt="${esc(alt)}"${lazy ? ` loading="lazy"` : ""} referrerpolicy="no-referrer" onload="this.parentElement.classList.add('ready')" onerror="this.parentElement.classList.add('broken')">`;

function planBoxHTML(n, type, site) {
  const groups = planGroups(n, site);
  if (!groups.length) return "";
  const [cur, list] = groups.find(([t]) => t === type) || groups[0];
  const main = list[0];
  const excl = (t) => { const m = siteModels(n, site).find((x) => x.type === t); return m?.excl ? `<small>${m.excl}㎡</small>` : ""; };
  const where = `${esc(main.src)}${main.page ? ` ${main.page}쪽` : ""}`;
  const link = main.src === "분양 홈페이지" ? safeUrl(n.homepage) : safeUrl(main.from);
  const src = link ? `<a href="${esc(link)}" target="_blank" rel="noopener">${where}</a>` : where;
  const thumb = (p) => { const name = planName(cur, p) + (p.kind === "입체" ? " 입체" : "");
    return `<button data-plan="${esc(p.url)}" aria-label="${esc(planTitle(n, cur, p))} 크게 보기">${planImg(p, planTitle(n, cur, p), true)}${name && name !== cur ? `<span>${esc(name)}</span>` : ""}</button>`; };
  return `<h4>${cur === SHEETS && groups.length === 1 ? "도면·사진" : "타입별 평면도"}</h4>
    ${groups.length > 1 || cur !== SHEETS ? `<div class="plan-tabs" role="tablist" aria-label="타입">${groups.map(([t]) =>
      `<button role="tab" data-plan-type="${esc(t)}" aria-selected="${t === cur}">${esc(t)}${excl(t)}</button>`).join("")}</div>` : ""}
    <button class="plan-main" data-plan="${esc(main.url)}" aria-label="${esc(planTitle(n, cur, main))} 크게 보기">${planImg(main, planTitle(n, cur, main))}</button>
    ${main.label && main.label !== cur ? `<p class="plan-cap">${esc(main.label)}</p>` : ""}
    ${list.length > 1 ? `<div class="plan-thumbs">${list.slice(1).map(thumb).join("")}</div>` : ""}
    <p class="note">출처: ${src}. ${cur === REST ? "어느 타입인지 확인하지 못한 그림이에요." : cur === SHEETS ? "공고에 실린 그림을 그대로 옮긴 거예요. 모집하는 호실은 공고문에서 확인하세요."
      : "자동으로 찾아 짝지은 그림이라, 계약 전에는 공고문·견본주택에서 다시 확인하세요."}</p>`;
}

// 평면도를 못 찾았을 때: 평면도를 볼 수 있는 곳으로 바로 가는 버튼
function planLinksHTML(n, site) {
  const files = (n.files || []).filter((f) => typeof f !== "string" && safeUrl(f.url));
  const links = files.filter((f) => PLAN_FILE.test(f.name)).map((f) => `<a class="btn" href="${esc(f.url)}" target="_blank" rel="noopener">📐 ${esc(f.name)}</a>`);
  const pdf = files.find((f) => !PLAN_FILE.test(f.name) && /공고|pdf/i.test(f.name));
  if (pdf) links.push(`<a class="btn" href="${esc(pdf.url)}" target="_blank" rel="noopener">📄 모집공고문</a>`);
  if (safeUrl(n.homepage)) links.push(`<a class="btn" href="${esc(n.homepage)}" target="_blank" rel="noopener">🏠 분양 홈페이지</a>`);
  if (n.cat !== "임대" || n.source === "청약홈") {
    links.push(`<a class="btn" href="https://m.land.naver.com/search/result/${encodeURIComponent(n.name)}" target="_blank" rel="noopener">📐 네이버 부동산</a>`);
  }
  const text = site && manySites(n).length ? "이 단지의 평면도는 아직 찾지 못했어요." : "아직 평면도 그림을 찾지 못했어요.";
  if (!links.length && !site) return "";
  return `<h4>평면도</h4><p class="note" style="margin-top:0">${text}${links.length ? " 아래에서 볼 수 있어요." : ""}</p>
    ${links.length ? `<div class="plan-links">${links.join("")}</div>` : ""}`;
}

// 평면도로 쓰지 않은 단지 이미지. 단지를 골랐으면 그 단지 것만 (어느 단지인지 모르는 그림은 늘 보여 준다)
const extraImages = (n, site) => {
  const used = new Set(plansOf(n).map((p) => p.url));
  return (n.images || []).filter((im) => !im.moved && safeUrl(im.url) && !used.has(im.url) && (!site || !im.site || im.site === site));
};
const thumbOf = (im) => /^plans\/[\w.-]+\.webp$/.test(im.thumb || "") ? im.thumb : im.url;
function hideThumb(img) { // 열리지 않는 그림은 숨기고, 하나도 안 열리면 제목까지 숨긴다
  const gallery = img.closest(".gallery");
  img.closest(".thumb").hidden = true;
  if (![...gallery.children].some((x) => !x.hidden)) gallery.closest(".section").hidden = true;
}
function imagesHTML(n, site) {
  const ims = extraImages(n, site);
  if (!ims.length) return "";
  const isImage = (u) => /\.(jpe?g|png|gif|webp)(\?|$)/i.test(u) || !/ImageView/i.test(u);
  return `<h4>단지 이미지</h4><div class="gallery">${ims.map((im) => isImage(im.url)
    ? `<button class="thumb" data-plan="${esc(im.url)}">
      <img src="${esc(thumbOf(im))}" alt="${esc(im.label)}" loading="lazy" referrerpolicy="no-referrer" onerror="hideThumb(this)">
      <span>${esc(im.label)}</span></button>`
    : `<a class="thumb thumb-link" href="${esc(im.url)}" target="_blank" rel="noopener"><span class="ph" aria-hidden="true">🖼</span><span>${esc(im.label)} ↗</span></a>`).join("")}</div>`;
}

const PLAN_FILE = /평면|도면|단위세대|타입별|주택형별|팜플렛|팜플릿|팸플릿|카탈로그|카다로그|브로슈어|리플렛|리플릿/;
function filesHTML(n) {
  if (!n.files?.length) return "";
  const link = (f) => typeof f === "string" ? esc(f)
    : safeUrl(f.url) ? `<a href="${esc(f.url)}" target="_blank" rel="noopener">${PLAN_FILE.test(f.name) ? "📐 " : ""}${esc(f.name)} ↗</a>` : esc(f.name);
  return `<div class="section"><h4>첨부 파일</h4><p class="note files" style="margin:0">${n.files.map(link).join("<br>")}</p></div>`;
}

/* ---------- 단지 고르기 (한 공고에 단지가 여러 곳일 때) ---------- */
const siteUnits = (n, x) => x.units || siteModels(n, x.name).reduce((sum, m) => sum + (m.site === x.name ? m.units || 0 : 0), 0);
function sitePickerHTML(n, site) {
  const sites = manySites(n);
  if (!sites.length) return "";
  const withPlan = new Set(plansOf(n).map((p) => p.site));
  const byGu = new Map();
  for (const x of sites) (byGu.get(x.gu || "") || byGu.set(x.gu || "", []).get(x.gu || "")).push(x);
  const option = (x) => `<option value="${esc(x.name)}"${x.name === site ? " selected" : ""}>${esc(x.name)}${withPlan.has(x.name) ? " 📐" : ""}</option>`;
  const x = siteByName(n, site);
  const units = siteUnits(n, x);
  const facts = [x.address || x.gu, units ? `${n.unitsBasis === "단지" ? "단지" : "모집"} ${units.toLocaleString()}세대` : "", x.unitsAll ? `단지 전체 ${x.unitsAll.toLocaleString()}세대` : "", x.built ? `${fmtMonth(x.built)} 준공` : ""].filter(Boolean);
  return `<h4>단지 고르기 · ${sites.length}곳</h4>
    <div class="site-pick">
      <button class="btn" data-site-step="-1" aria-label="이전 단지">‹</button>
      <select id="siteSelect" aria-label="단지">${[...byGu].map(([gu, list]) => gu ? `<optgroup label="${esc(gu)}">${list.map(option).join("")}</optgroup>` : list.map(option).join("")).join("")}</select>
      <button class="btn" data-site-step="1" aria-label="다음 단지">›</button>
    </div>
    <p class="note">${facts.map(esc).join(" · ")}</p>`;
}

// 단지 비교표: 단지·타입마다 한 줄 (대상이 여러 가지면 가장 낮은 임대 조건)
function compareRows(n) {
  const rows = [];
  for (const x of manySites(n)) {
    const ms = (n.models || []).filter((m) => m.site === x.name);
    const types = [...new Set(ms.map((m) => m.type))];
    if (!types.length) { rows.push({ site: x, units: x.units }); continue; }
    for (const type of types) {
      const same = ms.filter((m) => m.type === type);
      const low = same.filter((m) => m.deposit || m.monthly).sort((a, b) => (a.deposit || 0) - (b.deposit || 0) || (a.monthly || 0) - (b.monthly || 0))[0] || {};
      rows.push({ site: x, type, units: same.reduce((sum, m) => sum + (m.units || 0), 0), deposit: low.deposit, monthly: low.monthly, plan: same.some((m) => m.plan) });
    }
  }
  const by = {
    deposit: (a, b) => (a.deposit ?? 1e12) - (b.deposit ?? 1e12) || (a.monthly ?? 1e12) - (b.monthly ?? 1e12),
    units: (a, b) => (b.units || 0) - (a.units || 0),
    gu: (a, b) => (a.site.gu || "").localeCompare(b.site.gu || "", "ko"),
  }[state.compareSort];
  return by ? rows.sort(by) : rows;
}
function compareHTML(n, site) {
  if (!manySites(n).length) return "";
  const rows = compareRows(n);
  const has = (k) => rows.some((r) => r[k]);
  const monthly = has("monthly");
  const cols = ["단지", ...(has("type") ? ["타입"] : []), ...(has("units") ? [n.unitsBasis === "단지" ? "세대" : "모집"] : []), ...(has("deposit") ? ["보증금"] : []), ...(monthly ? ["월세"] : [])];
  const sorts = [["", "공고 순서"], ["gu", "구 이름순"], ...(has("deposit") ? [["deposit", "보증금 낮은 순"]] : []), ...(has("units") ? [["units", "세대 많은 순"]] : [])];
  return `<details class="compare"${state.compareOpen ? " open" : ""}><summary>전체 단지 비교표 (${manySites(n).length}곳)</summary>
    <label class="compare-sort"><span class="sr">정렬</span><select id="compareSort">${sorts.map(([k, label]) => `<option value="${k}"${k === state.compareSort ? " selected" : ""}>${label}</option>`).join("")}</select></label>
    <div class="table-scroll tall"><table class="models"><thead><tr>${cols.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr data-site="${esc(r.site.name)}"${r.site.name === site ? ` class="on"` : ""}>
      <td><button class="link" data-site="${esc(r.site.name)}">${esc(r.site.name)}</button><small>${esc(r.site.gu || "")}</small></td>
      ${has("type") ? `<td>${esc(r.type || "-")}${r.plan ? " 📐" : ""}</td>` : ""}${has("units") ? `<td>${r.units ? r.units.toLocaleString() : "-"}</td>` : ""}
      ${has("deposit") ? `<td>${r.deposit ? money(r.deposit) : "-"}</td>` : ""}${monthly ? `<td>${r.monthly ? won(r.monthly) : "-"}</td>` : ""}</tr>`).join("")}</tbody></table></div>
    <p class="note">단지를 누르면 그 단지의 평면도와 위치를 볼 수 있어요.${has("deposit") ? " 임대 조건은 대상별로 다르면 가장 낮은 값이에요." : ""}</p></details>`;
}

/* ---------- 지도 (Leaflet + OpenStreetMap, 상세를 열 때만 불러옴) ---------- */
const PRECISION = { "주소": [16, 120, "주소 기준"], "동": [15, 450, "동 기준 대략적인 위치"], "구": [13, 1800, "시·군·구 중심이라 대략적인 위치"] };
let leafletReady = null;
let mapObj = null;
function loadLeaflet() {
  if (window.L) return Promise.resolve();
  if (leafletReady) return leafletReady;
  leafletReady = new Promise((resolve, reject) => {
    const css = document.createElement("link");
    css.rel = "stylesheet";
    css.href = "https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css";
    document.head.appendChild(css);
    const js = document.createElement("script");
    js.src = "https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js";
    js.onload = resolve;
    js.onerror = () => { leafletReady = null; reject(); };
    document.head.appendChild(js);
  });
  return leafletReady;
}
function mapQuery(n, site) {
  const x = site && siteByName(n, site);
  return (x ? x.address || [regionOf(n), x.gu, x.name].filter(Boolean).join(" ") : n.address) || [regionOf(n), n.gu, n.name].filter(Boolean).join(" ");
}
const sitePins = (n) => manySites(n).filter((x) => x.geo);
function mapLinksHTML(n, site) {
  const q = encodeURIComponent(mapQuery(n, site));
  return `<a class="btn" href="https://map.kakao.com/?q=${q}" target="_blank" rel="noopener">카카오맵 ↗</a>
    <a class="btn" href="https://map.naver.com/p/search/${q}" target="_blank" rel="noopener">네이버지도 ↗</a>`;
}
function mapHTML(n, site) {
  if (!n.geo && !n.address && !n.gu) return "";
  const pins = sitePins(n).length;
  const note = pins ? `점을 누르면 그 단지를 볼 수 있어요.${pins < manySites(n).length ? ` 위치를 확인한 ${pins}곳만 표시했어요.` : ""}`
    : n.geo ? `${(PRECISION[n.geo.precision] || PRECISION["구"])[2]}이에요.` : "";
  return `<div class="section"><h4>위치</h4>
    ${pins || n.geo ? `<div id="map" class="map${pins ? " tall" : ""}" role="img" aria-label="${esc(n.name)} 위치 지도"></div><p class="note">${note}</p>` : ""}
    <div class="maplinks" id="mapLinks">${mapLinksHTML(n, site)}</div></div>`;
}
const PIN = { radius: 6, weight: 1.5, color: "#fff", fillColor: "#2459e0", fillOpacity: 0.9 };
const PIN_ON = { radius: 10, weight: 2.5, color: "#fff", fillColor: "#d6336c", fillOpacity: 1 };
let pinByName = new Map();
function focusPin(site, move = true) {
  for (const [name, pin] of pinByName) { pin.setStyle(name === site ? PIN_ON : PIN); pin.setRadius(name === site ? PIN_ON.radius : PIN.radius); }
  const pin = pinByName.get(site);
  if (!pin || !mapObj) return;
  pin.bringToFront();
  if (move) mapObj.setView(pin.getLatLng(), Math.max(mapObj.getZoom(), 14));
}
async function drawMap(n) {
  if (mapObj) { mapObj.remove(); mapObj = null; }
  pinByName = new Map();
  const pins = sitePins(n);
  if (!(n.geo || pins.length) || !$("#map")) return;
  try { await loadLeaflet(); } catch { if ($("#map")) $("#map").hidden = true; return; }
  const el = $("#map");
  if (!el || state.open !== n.id || mapObj) return;
  mapObj = L.map(el, { scrollWheelZoom: false, zoomControl: true });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(mapObj);
  if (pins.length) {
    mapObj.fitBounds(pins.map((x) => x.geo), { padding: [24, 24], maxZoom: 15, animate: false });
    for (const x of pins) {
      const pin = L.circleMarker(x.geo, PIN).addTo(mapObj).bindTooltip(esc(x.name), { direction: "top" });
      pin.on("click", () => chooseSite(x.name, { move: false }));
      pinByName.set(x.name, pin);
    }
    focusPin(state.site, false);
  } else {
    const [zoom, radius] = PRECISION[n.geo.precision] || PRECISION["구"];
    const at = [n.geo.lat, n.geo.lng];
    mapObj.setView(at, zoom);
    L.circle(at, { radius, color: "#d6336c", weight: 2, fillOpacity: 0.12 }).addTo(mapObj);
    if (n.geo.precision === "주소") L.circleMarker(at, { radius: 6, color: "#d6336c", fillOpacity: 1 }).addTo(mapObj);
  }
  const map = mapObj;
  setTimeout(() => {
    if (mapObj !== map) return; // 그 사이 다른 공고를 열었다
    map.invalidateSize();
    if (pins.length) map.fitBounds(pins.map((x) => x.geo), { padding: [24, 24], maxZoom: 15, animate: false });
  }, 60);
}

/* ---------- 이미지 크게 보기 (같은 공고의 그림끼리 앞뒤로 넘긴다) ---------- */
let shots = [], shotAt = 0, turn = 0;
function shotsOf(n, site) {
  const plans = planGroups(n, site).flatMap(([t, list]) => list.map((p) => ({ url: p.url, title: planTitle(n, t, p) })));
  const images = extraImages(n, site).map((im) => ({ url: im.url, small: thumbOf(im), title: im.label || im.name || "" }));
  return [...plans, ...images].filter((x, i, all) => all.findIndex((y) => y.url === x.url) === i);
}
function openViewer(url) {
  let at = shots.findIndex((x) => x.url === url);
  if (at < 0) { shots = [...shots, { url, title: "" }]; at = shots.length - 1; }
  shotAt = at;
  if (!$("#viewer").open) $("#viewer").showModal();
  showShot();
}
function showShot(step = 0) {
  if (!shots.length) return;
  shotAt = (shotAt + step + shots.length) % shots.length;
  const { url, small, title } = shots[shotAt], at = shotAt;
  turn = 0;
  $("#viewer").classList.remove("zoom");
  $("#viewerImg").src = small || url;
  if (small && small !== url) { // 원본은 몇 MB 라서, 다 받을 때까지 작은 그림을 먼저 보여 준다 (원본이 안 열리면 작은 그림 그대로)
    const full = new Image();
    full.referrerPolicy = "no-referrer";
    full.onload = () => { if (shotAt === at && shots[at]?.url === url) $("#viewerImg").src = url; };
    full.src = url;
  }
  $("#viewerImg").alt = title;
  $("#viewerTitle").textContent = title;
  $("#viewerCount").textContent = shots.length > 1 ? `${shotAt + 1}/${shots.length}` : "";
  $("#viewerOpen").href = url;
  for (const b of document.querySelectorAll("[data-shot]")) b.hidden = shots.length < 2;
  fitShot();
}
// 그림을 창에 맞춘다. 옆으로 누워 찍힌 도면은 돌려 보고, 한 번 누르면 확대한다
function fitShot() {
  const img = $("#viewerImg"), body = $(".viewer-body"), stage = $(".viewer-stage");
  if (!img.naturalWidth || !body.clientWidth) return;
  const side = turn % 180 !== 0;
  const [w, h] = side ? [img.naturalHeight, img.naturalWidth] : [img.naturalWidth, img.naturalHeight];
  const fit = Math.min(body.clientWidth / w, body.clientHeight / h) * ($("#viewer").classList.contains("zoom") ? 2.4 : 1);
  stage.style.width = `${Math.max(body.clientWidth, w * fit)}px`;
  stage.style.height = `${Math.max(body.clientHeight, h * fit)}px`;
  img.style.width = `${img.naturalWidth * fit}px`;
  img.style.height = `${img.naturalHeight * fit}px`;
  img.style.transform = `translate(-50%, -50%) rotate(${turn}deg)`;
}
function zoomShot(e) {
  const body = $(".viewer-body"), box = body.getBoundingClientRect();
  const [fx, fy] = [(e.clientX - box.left) / box.width, (e.clientY - box.top) / box.height];
  $("#viewer").classList.toggle("zoom");
  fitShot();
  body.scrollLeft = (body.scrollWidth - body.clientWidth) * fx; // 누른 자리를 가운데 가까이
  body.scrollTop = (body.scrollHeight - body.clientHeight) * fy;
}

// 고른 단지에 맞춰 평면도·표·지도를 바꾼다
const planSection = (n, site, type) => planBoxHTML(n, type, site) || planLinksHTML(n, site);
function chooseSite(name, { move = true, scroll = false } = {}) {
  const n = notices.find((x) => x.id === state.open);
  if (!n || !siteByName(n, name)) return;
  state.site = name;
  $("#sitePick").innerHTML = sitePickerHTML(n, name);
  $("#planBox").innerHTML = planSection(n, name);
  $("#modelBox").innerHTML = modelsHTML(n, name);
  if ($("#imageBox")) { $("#imageBox").hidden = false; $("#imageBox").innerHTML = imagesHTML(n, name); }
  if ($("#mapLinks")) $("#mapLinks").innerHTML = mapLinksHTML(n, name);
  for (const tr of document.querySelectorAll(".compare tr[data-site]")) tr.classList.toggle("on", tr.dataset.site === name);
  shots = shotsOf(n, name);
  focusPin(name, move);
  if (scroll) $("#sitePick").scrollIntoView({ block: "start", behavior: "smooth" });
  writeHash();
}

function openDetail(id, { push = true, site = null } = {}) {
  const n = notices.find((x) => x.id === id);
  if (!n) return;
  if (state.open !== id) { state.compareOpen = false; state.compareSort = ""; }
  state.site = manySites(n).some((x) => x.name === site) ? site : firstSite(n);
  const st = statusOf(n);
  const kv = [];
  if (n.units) kv.push([{ "단지": "단지 전체 (모집 인원 아님)", "모집": `모집 세대${(n.models || []).some((m) => m.reserve) ? " (예비 포함)" : ""}` }[n.unitsBasis] || "공급 세대",
    `${n.units.toLocaleString()}세대${n.unitsAll ? ` (전체 ${n.unitsAll.toLocaleString()})` : ""}`]);
  if (rentText(n)) kv.push(["임대 조건(최소)", rentText(n)]);
  if (n.complexes?.length) kv.push(["단지", n.complexes.join(", ")]);
  if (n.priceMin) kv.push(["분양가", n.priceMin === n.priceMax ? money(n.priceMin) : `${moneyShort(n.priceMin)} ~ ${moneyShort(n.priceMax)}`]);
  if (n.area) kv.push(["전용면적", n.area]);
  if (n.moveIn) kv.push(["입주 예정", fmtMonth(n.moveIn)]);
  if (n.builder) kv.push(["시공사", n.builder]);
  if (n.supplier) kv.push(["공급 주체", n.supplier]);
  if (n.tel) kv.push(["문의", fmtTel(n.tel)]);
  const links = [];
  if (safeUrl(n.url)) links.push(`<a class="btn primary" href="${esc(n.url)}" target="_blank" rel="noopener">공고 원문 보기 ↗</a>`);
  if (safeUrl(n.homepage)) links.push(`<a class="btn" href="${esc(n.homepage)}" target="_blank" rel="noopener">분양 홈페이지 ↗</a>`);
  for (const l of n.links || []) if (safeUrl(l.url)) links.push(`<a class="btn" href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.label)} ↗</a>`);
  const tags = [...(n.targets || []), ...(n.tags || [])];
  const timeline = timelineHTML(n);

  $("#detailBody").innerHTML = `
    <div class="sheet-head">
      <div>
        <div class="card-top">
          <span class="badge ${st.key}">${esc(st.label)}</span>
          <span class="kind ${kindClass(n)}">${esc(n.kind)}</span>
          <span class="sector ${sectorOf(n) === "민간" ? "pvt" : "pub"}">${sectorOf(n)}</span>
          <span class="src" style="margin-left:0">${esc(n.source)}</span>
        </div>
        <h2 id="dTitle">${esc(n.name)}</h2>
        <p class="where">${esc(manySites(n).length ? guText(n) : n.address || n.sites?.[0]?.address || [regionOf(n), guText(n)].filter(Boolean).join(" "))}</p>
      </div>
      <button class="close" data-close aria-label="닫기">×</button>
    </div>
    ${kv.length ? `<div class="section"><dl class="kv">${kv.map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl></div>` : ""}
    ${KIND_NOTES[n.kind] ? `<div class="section"><h4>${esc(n.kind)}란?</h4><p class="kind-detail">${KIND_NOTES[n.kind][1]}</p></div>` : ""}
    <div class="section"><h4>일정</h4>${timeline || `<p class="note">접수 일정을 찾지 못했어요. 공고문 원문에서 확인해 주세요.</p>`}
      ${["본문", "공고문"].includes(n.dateBasis) ? `<p class="note">${esc(n.source)} ${n.dateBasis === "본문" ? "공고 본문" : "공고문 파일"}에서 자동으로 읽은 일정이에요. 원문과 꼭 대조해 주세요.</p>` : ""}
      ${n.stale ? `<p class="note">오늘 이 출처를 새로 확인하지 못해 지난 정보를 보여주고 있어요.</p>` : ""}</div>
    ${state.site ? `<div class="section" id="sitePick">${sitePickerHTML(n, state.site)}</div>` : ""}
    <div class="section plan-box" id="planBox">${planSection(n, state.site)}</div>
    ${n.models?.length ? `<div class="section"><h4>주택형별 공급</h4><div id="modelBox">${modelsHTML(n, state.site)}</div></div>` : ""}
    ${extraImages(n).length ? `<div class="section" id="imageBox">${imagesHTML(n, state.site)}</div>` : ""}
    ${state.site ? `<div class="section" id="compareBox">${compareHTML(n, state.site)}</div>` : ""}
    ${mapHTML(n, state.site)}
    ${tags.length ? `<div class="section"><h4>대상·특징</h4><div class="tags-row">${tags.map((t) => `<span>${esc(t)}</span>`).join("")}</div></div>` : ""}
    ${filesHTML(n)}
    <div class="actions">
      ${links.join("")}
      <button class="btn" data-ics="${esc(n.id)}">📅 캘린더에 추가</button>
      <button class="btn" data-share="${esc(n.id)}">🔗 링크 공유</button>
      <button class="btn" data-star="${esc(n.id)}" aria-pressed="${favs.has(n.id)}">${favs.has(n.id) ? "★ 관심 해제" : "☆ 관심 공고"}</button>
    </div>`;
  shots = shotsOf(n, state.site);
  const dlg = $("#detail");
  if (!dlg.open) dlg.showModal();
  dlg.scrollTop = 0;
  state.open = id;
  if (push) writeHash();
  drawMap(n);
}

function closeDetail() {
  const dlg = $("#detail");
  if (dlg.open) dlg.close();
}

/* ---------- 캘린더 파일(.ics) ---------- */
function icsFor(n) {
  const d = n.dates || {};
  const ymd = (iso) => iso.replace(/-/g, "");
  const ev = [];
  const add = (a, b, title) => {
    if (!a) return;
    ev.push(["BEGIN:VEVENT", `UID:${n.id}-${title}@seoul-house`, `DTSTAMP:${ymd(TODAY)}T000000Z`,
      `DTSTART;VALUE=DATE:${ymd(a)}`, `DTEND;VALUE=DATE:${ymd(addDays(b || a, 1))}`,
      `SUMMARY:[${title}] ${n.name}`.replace(/[,;]/g, "\\$&"),
      safeUrl(n.url) ? `URL:${n.url}` : "", "END:VEVENT"].filter(Boolean).join("\r\n"));
  };
  add(d.special_start, d.special_end, "특별공급");
  add(d.rank1_start, d.rank1_end, "1순위");
  if (!d.special_start && !d.rank1_start) add(d.start, d.end, "청약 접수");
  add(d.winner, null, "당첨 발표");
  add(d.contract_start, d.contract_end, "계약");
  if (!ev.length) return null;
  return ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//seoul-house//KO", "CALSCALE:GREGORIAN", ...ev, "END:VCALENDAR"].join("\r\n");
}
function downloadIcs(id) {
  const n = notices.find((x) => x.id === id);
  const text = n && icsFor(n);
  if (!text) return toast("캘린더에 넣을 일정이 없어요");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/calendar" }));
  a.download = `${n.name.slice(0, 30)}.ics`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

async function share(id) {
  const n = notices.find((x) => x.id === id);
  const site = state.open === id && state.site ? `&site=${encodeURIComponent(state.site)}` : "";
  const url = `${location.origin}${location.pathname}#n=${encodeURIComponent(id)}${site}`;
  const st = statusOf(n);
  if (navigator.share) {
    try { await navigator.share({ title: n.name, text: `${n.name} (${st.label})`, url }); return; } catch { /* 취소 */ return; }
  }
  try { await navigator.clipboard.writeText(url); toast("링크를 복사했어요"); } catch { prompt("이 링크를 복사하세요", url); }
}

let toastTimer;
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 1800);
}

/* ---------- 주소창(#)에 필터 저장 → 링크로 공유 가능 ---------- */
function writeHash() {
  const p = new URLSearchParams();
  if (state.tab !== "분양") p.set("tab", state.tab);
  if (state.sector) p.set("sector", state.sector);
  if (state.region !== "서울") p.set("region", state.region || "all");
  if (state.q) p.set("q", state.q);
  if (state.kind) p.set("kind", state.kind);
  if (state.gu) p.set("gu", state.gu);
  if (state.plans) p.set("plans", "1");
  if (state.view !== "list") p.set("view", state.view);
  if ($("#detail").open && state.open) {
    p.set("n", state.open);
    if (state.site) p.set("site", state.site);
  }
  const h = p.toString();
  history.replaceState(null, "", h ? `#${h}` : location.pathname + location.search);
}
function readHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  if (TABS.includes(p.get("tab"))) state.tab = p.get("tab");
  if (["공공", "민간"].includes(p.get("sector"))) state.sector = p.get("sector");
  if (["경기", "인천"].includes(p.get("region"))) state.region = p.get("region");
  if (p.get("region") === "all") state.region = "";
  state.q = p.get("q") || "";
  state.kind = p.get("kind") || "";
  state.gu = p.get("gu") || "";
  state.plans = p.get("plans") === "1";
  if (p.get("view") === "agenda") state.view = "agenda";
  return { openId: p.get("n"), site: p.get("site") };
}

/* ---------- 이벤트 ---------- */
function bind() {
  document.querySelector(".tabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-tab]"); if (!b) return;
    state.tab = b.dataset.tab; state.kind = ""; state.stat = ""; render();
  });
  $("#q").addEventListener("input", (e) => { state.q = e.target.value.trim(); render(); });
  $("#regionSeg").addEventListener("click", (e) => {
    const b = e.target.closest("[data-region]"); if (!b) return;
    state.region = b.dataset.region; state.gu = ""; state.kind = ""; render();
  });
  $("#sectorSeg").addEventListener("click", (e) => {
    const b = e.target.closest("[data-sector]"); if (!b) return;
    state.sector = b.dataset.sector; state.kind = ""; render();
  });
  $("#viewer").addEventListener("click", (e) => { if (e.target === $("#viewer")) $("#viewer").close(); });
  $("#viewer").addEventListener("keydown", (e) => { if (e.key === "ArrowLeft") showShot(-1); if (e.key === "ArrowRight") showShot(1); });
  $("#viewerImg").addEventListener("click", zoomShot);
  $("#viewerImg").addEventListener("load", fitShot);
  $("#viewerTurn").addEventListener("click", () => { turn = (turn + 90) % 360; fitShot(); });
  window.addEventListener("resize", () => { if ($("#viewer").open) fitShot(); });
  $("#kind").addEventListener("change", (e) => { state.kind = e.target.value; render(); });
  $("#gu").addEventListener("change", (e) => { state.gu = e.target.value; render(); });
  $("#sort").addEventListener("change", (e) => { state.sort = e.target.value; render(); });
  $("#stats").addEventListener("click", (e) => {
    const b = e.target.closest("[data-k]"); if (!b) return;
    state.stat = state.stat === b.dataset.k ? "" : b.dataset.k; render();
  });
  $("#statusChips").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.fav) state.fav = !state.fav;
    else if (b.dataset.hasPlans) state.plans = !state.plans;
    else { const s = b.dataset.status; state.statuses.has(s) ? state.statuses.delete(s) : state.statuses.add(s); }
    state.stat = ""; render();
  });
  $("#targetChips").addEventListener("click", (e) => {
    const b = e.target.closest("[data-target]"); if (!b) return;
    const t = b.dataset.target; state.targets.has(t) ? state.targets.delete(t) : state.targets.add(t); render();
  });
  document.querySelector(".viewbar .seg").addEventListener("click", (e) => {
    const b = e.target.closest("[data-view]"); if (!b) return;
    state.view = b.dataset.view; render();
  });
  document.addEventListener("click", (e) => {
    const star = e.target.closest("[data-star]");
    if (star) {
      e.stopPropagation(); toggleFav(star.dataset.star);
      const dlgOpen = $("#detail").open;
      render(); if (dlgOpen) openDetail(star.dataset.star, { push: false, site: state.site });
      return;
    }
    const tab = e.target.closest("[data-plan-type]");
    if (tab) {
      const n = notices.find((x) => x.id === state.open);
      const at = $(".plan-tabs").scrollLeft;
      $("#planBox").innerHTML = planBoxHTML(n, tab.dataset.planType, state.site);
      $(".plan-tabs").scrollLeft = at;
      return;
    }
    const plan = e.target.closest("[data-plan]"); if (plan) return openViewer(plan.dataset.plan);
    const step = e.target.closest("[data-shot]"); if (step) return showShot(Number(step.dataset.shot));
    const flip = e.target.closest("[data-site-step]");
    if (flip) {
      const names = [...$("#siteSelect").options].map((o) => o.value); // 고르기 상자에 보이는 차례(구별)대로
      return chooseSite(names[(names.indexOf(state.site) + Number(flip.dataset.siteStep) + names.length) % names.length]);
    }
    const row = e.target.closest(".compare [data-site]"); if (row) return chooseSite(row.dataset.site, { scroll: true });
    if (e.target.closest("[data-viewer-close]")) return $("#viewer").close();
    const ics = e.target.closest("[data-ics]"); if (ics) return downloadIcs(ics.dataset.ics);
    const sh = e.target.closest("[data-share]"); if (sh) return share(sh.dataset.share);
    if (e.target.closest("[data-close]")) return closeDetail();
    const card = e.target.closest(".card, .ev");
    if (card) openDetail(card.dataset.id);
  });
  $("#list").addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && e.target.matches(".card")) { e.preventDefault(); openDetail(e.target.dataset.id); }
  });
  const dlg = $("#detail");
  dlg.addEventListener("click", (e) => { if (e.target === dlg) closeDetail(); });
  dlg.addEventListener("change", (e) => {
    if (e.target.id === "siteSelect") chooseSite(e.target.value);
    if (e.target.id === "compareSort") {
      state.compareSort = e.target.value;
      $("#compareBox").innerHTML = compareHTML(notices.find((x) => x.id === state.open), state.site);
    }
  });
  dlg.addEventListener("toggle", (e) => { if (e.target.matches?.(".compare")) state.compareOpen = e.target.open; }, true);
  dlg.addEventListener("close", () => { state.open = null; state.site = null; if (mapObj) { mapObj.remove(); mapObj = null; } writeHash(); });
}

async function load() {
  const bust = `?v=${TODAY}-${new Date().getHours()}`;
  try {
    const [a, b] = await Promise.all([fetch(`data/notices.json${bust}`), fetch(`data/meta.json${bust}`)]);
    notices = a.ok ? await a.json() : [];
    meta = b.ok ? await b.json() : {};
    for (const n of notices) { // 예전 형식으로 저장된 평면도 (다음 자동 업데이트 때 새 형식으로 바뀐다)
      n.plans ||= (n.homePlans || []).map((x) => ({ url: x.url, types: x.type ? [x.type] : [], src: "분양 홈페이지", kind: x.kind }));
    }
  } catch {
    notices = []; meta = {};
    $("#updated").textContent = "데이터를 불러오지 못했어요";
  }
}

(async function init() {
  const { openId, site } = readHash();
  $("#q").value = state.q;
  bind();
  await load();
  render();
  if (openId) {
    const target = notices.find((x) => x.id === openId);
    if (target && state.region && regionOf(target) !== state.region) { state.region = regionOf(target); render(); }
    openDetail(openId, { site });
  }
})();
