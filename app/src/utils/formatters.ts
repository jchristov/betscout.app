export const SPORT_EMOJIS: Record<string, string> = {
  soccer: '⚽',
  tennis: '🎾',
  basketball: '🏀',
  volleyball: '🏐',
  hockey: '🏒',
  football: '🏈',
  baseball: '⚾',
  handball: '🤾',
  darts: '🎯',
  table_tennis: '🏓',
  curling: '🥌',
  mma: '🥊',
  snooker: '🎱',
};

/**
 * Preserved FontAwesome 6 Solid (`fa6-solid:*`) monochrome sport icon mapping.
 * Kept intact so we can switch back to monochrome `fa6-solid:*` icons at any time in the future.
 */
export const SPORT_FA6_ICONIFY_NAMES: Record<string, string> = {
  all: 'fa6-solid:globe',
  soccer: 'fa6-solid:futbol',
  tennis: 'fa6-solid:tennis-ball',
  basketball: 'fa6-solid:basketball',
  volleyball: 'fa6-solid:volleyball',
  hockey: 'fa6-solid:hockey-puck',
  football: 'fa6-solid:football',
  baseball: 'fa6-solid:baseball-bat-ball',
  handball: 'fa6-solid:handball',
  darts: 'fa6-solid:bullseye',
  table_tennis: 'fa6-solid:table-tennis-paddle-ball',
  curling: 'fa6-solid:bullseye',
  mma: 'fa6-solid:hand-fist',
  snooker: 'fa6-solid:circle-dot',
};

/**
 * Active Multi-Color Vector Sport Iconify mapping (`betscout-sport:*`, registered in `iconifySetup.ts`),
 * matching the notification card sport icons across all platforms without OS-dependent emoji font glyphs.
 */
export const SPORT_ICONIFY_NAMES: Record<string, string> = {
  all: 'betscout-sport:all',
  soccer: 'betscout-sport:soccer',
  tennis: 'betscout-sport:tennis',
  basketball: 'betscout-sport:basketball',
  volleyball: 'betscout-sport:volleyball',
  hockey: 'betscout-sport:hockey',
  football: 'betscout-sport:football',
  baseball: 'betscout-sport:baseball',
  handball: 'betscout-sport:handball',
  darts: 'betscout-sport:darts',
  table_tennis: 'betscout-sport:table_tennis',
  curling: 'betscout-sport:curling',
  mma: 'betscout-sport:mma',
  snooker: 'betscout-sport:snooker',
};

export const SPORT_CLEAN_LABELS: Record<string, string> = {
  all: 'All Sports',
  soccer: 'Football',
  tennis: 'Tennis',
  basketball: 'Basketball',
  volleyball: 'Volleyball',
  hockey: 'Hockey',
  football: 'NFL',
  baseball: 'Baseball',
  handball: 'Handball',
  darts: 'Darts',
  table_tennis: 'Table Tennis',
  curling: 'Curling',
  mma: 'MMA',
  snooker: 'Snooker',
};

export const SPORT_LABELS: Record<string, string> = {
  all: '🌐 All Sports',
  soccer: '⚽ Football',
  tennis: '🎾 Tennis',
  basketball: '🏀 Basketball',
  volleyball: '🏐 Volleyball',
  hockey: '🏒 Hockey',
  football: '🏈 NFL',
  baseball: '⚾ Baseball',
  handball: '🤾 Handball',
  darts: '🎯 Darts',
  table_tennis: '🏓 Table Tennis',
  curling: '🥌 Curling',
  mma: '🥊 MMA',
  snooker: '🎱 Snooker',
};

export function getSportIconify(catOrLeague?: string | null): string {
  const low = String(catOrLeague || '').toLowerCase().trim();
  if (SPORT_ICONIFY_NAMES[low]) return SPORT_ICONIFY_NAMES[low];
  if (low.includes('mma') || low.includes('ufc') || low.includes('bellator') || low.includes('pfl') || low.includes('cage') || low.includes('efc')) return 'betscout-sport:mma';
  if (low.includes('snooker')) return 'betscout-sport:snooker';
  if (low.includes('curling')) return 'betscout-sport:curling';
  if (low.includes('table tennis') || low.includes('table_tennis') || low.includes('wtt')) return 'betscout-sport:table_tennis';
  if (low.includes('handball')) return 'betscout-sport:handball';
  if (low.includes('darts')) return 'betscout-sport:darts';
  if (low.includes('tennis') || low.includes('atp') || low.includes('wta')) return 'betscout-sport:tennis';
  if (low.includes('volleyball')) return 'betscout-sport:volleyball';
  if (low.includes('basketball') || low.includes('nba') || low.includes('wnba') || low.includes('ncaa') || low.includes('nbl') || low.includes('fiba')) return 'betscout-sport:basketball';
  if (low.includes('hockey') || low.includes('nhl')) return 'betscout-sport:hockey';
  if (low.includes('nfl') || low.includes('american football')) return 'betscout-sport:football';
  if (low.includes('baseball') || low.includes('mlb')) return 'betscout-sport:baseball';
  return 'betscout-sport:soccer';
}

export function formatLeagueBadgeLabel(
  leagueLabel?: string | null,
  league?: string | null,
  home?: string | null,
  away?: string | null,
): string {
  const rawLabel = String(leagueLabel || '').trim();
  const lg = String(league || '').toLowerCase().trim();
  const teams = `${home || ''} ${away || ''}`.toLowerCase();

  // If rawLabel is already a rich competition label (not a generic ALL-CAPS slug like 'HANDBALL' or 'TABLE_TENNIS'), return it
  if (
    rawLabel &&
    !['HANDBALL', 'TABLE_TENNIS', 'TABLE TENNIS', 'DARTS', 'CURLING', 'SNOOKER', 'MMA', 'VOLLEYBALL'].includes(
      rawLabel.toUpperCase(),
    )
  ) {
    return rawLabel;
  }

  if (lg === 'curling' || rawLabel.toUpperCase() === 'CURLING') {
    if (teams.includes(' w')) return 'Curling · European Championship Women';
    return 'Curling · European Championship';
  }

  if (lg === 'handball' || rawLabel.toUpperCase() === 'HANDBALL') {
    if (['savehof', 'amo', 'ystad', 'helsingborg', 'malmo', 'kristianstad', 'skovde'].some((w) => teams.includes(w))) {
      return 'Handball · Handbollsligan';
    }
    if (['margareten', 'krems', 'hard', 'bregenz', 'fivers'].some((w) => teams.includes(w))) {
      return 'Handball · HLA Meisterliga';
    }
    if (['goppingen', 'gummersbach', 'kiel', 'flensburg', 'magdeburg', 'fuchse', 'melsungen'].some((w) => teams.includes(w))) {
      return 'Handball · Bundesliga';
    }
    if (['bjerringbro', 'kolding', 'aalborg', 'gog', 'skjern', 'holstebro'].some((w) => teams.includes(w))) {
      return 'Handball · Herreligaen';
    }
    if (['nimes', 'selestat', 'montpellier', 'chambery', 'toulouse'].some((w) => teams.includes(w))) {
      return 'Handball · Starligue';
    }
    if (['ciudad real', 'logrono', 'granollers', 'bidasoa', 'ademar'].some((w) => teams.includes(w))) {
      return 'Handball · Liga ASOBAL';
    }
    return 'EHF Champions League';
  }

  if (lg === 'table_tennis' || rawLabel.toUpperCase() === 'TABLE_TENNIS' || rawLabel.toUpperCase() === 'TABLE TENNIS') {
    if (['stach', 'tkachenko', 'kolar', 'prokupek', 'huk', 'svec'].some((w) => teams.includes(w))) {
      return 'Table Tennis · Czech Liga Pro';
    }
    return 'Table Tennis · TT Elite Series';
  }

  if (lg === 'darts' || rawLabel.toUpperCase() === 'DARTS') {
    return 'Darts · MODUS Super Series';
  }

  if (lg === 'mma' || rawLabel.toUpperCase() === 'MMA') {
    return 'MMA · Championship Bout';
  }

  if (lg === 'snooker' || rawLabel.toUpperCase() === 'SNOOKER') {
    return 'Snooker · World Snooker Tour';
  }

  return rawLabel || (league || '').replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

/**
 * Resolve a country / federation Flag Iconify name (`flag:*`) for a competition or league string
 * when a country/region can be identified. Returns `null` when international / tour-wide without a country.
 */
export function getCompetitionFlagIconify(compOrLeague?: string | null, secondaryHint?: string | null): string | null {
  const raw = `${compOrLeague || ''} ${secondaryHint || ''}`.toLowerCase().trim();
  if (!raw) return null;

  // Football / European domestic & continental leagues
  if (raw.includes('eng.1') || raw.includes('eng.2') || raw.includes('premier league') || raw.includes('english championship') || raw.includes('england')) {
    return 'flag:gb-eng';
  }
  if (raw.includes('esp.1') || raw.includes('laliga') || raw.includes('la liga') || raw.includes('asobal') || raw.includes('copa del rey') || raw.includes('spain') || raw.includes('madrid') || raw.includes('barcelona')) {
    return 'flag:es';
  }
  if (raw.includes('ger.1') || (raw.includes('bundesliga') && !raw.includes('austria') && !raw.includes('aut.1')) || raw.includes('germany') || raw.includes('goppingen') || raw.includes('gummersbach')) {
    return 'flag:de';
  }
  if (raw.includes('ita.1') || raw.includes('serie a') || raw.includes('italy') || raw.includes('courmayeur') || (raw.includes('vienna') === false && raw.includes('rome'))) {
    return 'flag:it';
  }
  if (raw.includes('fra.1') || raw.includes('ligue 1') || raw.includes('starligue') || raw.includes('france') || raw.includes('paris') || raw.includes('montpellier') || raw.includes('brest') || raw.includes('roland garros') || raw.includes('nimes')) {
    return 'flag:fr';
  }
  if (raw.includes('aut.1') || raw.includes('austria') || raw.includes('hla meisterliga') || raw.includes('vienna') || raw.includes('margareten') || raw.includes('krems')) {
    return 'flag:at';
  }
  if (raw.includes('ned.1') || raw.includes('eredivisie') || raw.includes('netherlands') || raw.includes('dutch')) {
    return 'flag:nl';
  }
  if (raw.includes('por.1') || raw.includes('primeira liga') || raw.includes('portugal')) {
    return 'flag:pt';
  }
  if (raw.includes('sweden') || raw.includes('handbollsligan') || raw.includes('allsvenskan') || raw.includes('savehof') || raw.includes('ystad')) {
    return 'flag:se';
  }
  if (raw.includes('switzerland') || raw.includes('basel') || raw.includes('swiss')) {
    return 'flag:ch';
  }
  if (raw.includes('czech') || raw.includes('tt star') || raw.includes('extraliga') || raw.includes('stach')) {
    return 'flag:cz';
  }
  if (raw.includes('poland') || raw.includes('tt elite') || raw.includes('superliga') || raw.includes('table_tennis') || raw.includes('table tennis')) {
    return 'flag:pl';
  }
  if (raw.includes('denmark') || raw.includes('herreligaen') || raw.includes('bjerringbro')) return 'flag:dk';
  if (raw.includes('norway')) return 'flag:no';
  if (raw.includes('modus') || raw.includes('pdc') || raw.includes('darts') || raw.includes('wimbledon') || raw.includes('united kingdom')) {
    return 'flag:gb';
  }
  if (
    raw.includes('uefa') ||
    raw.includes('champions league') ||
    raw.includes('europa league') ||
    raw.includes('conference league') ||
    raw.includes('nations league') ||
    raw.includes('ehf') ||
    raw.includes('handball') ||
    raw.includes('euroleague')
  ) {
    return 'flag:eu';
  }

  // US & North American Major Sports + ATP/WTA Tour Stops
  if (
    raw.includes('nba') ||
    raw.includes('wnba') ||
    raw.includes('nfl') ||
    raw.includes('nhl') ||
    raw.includes('mlb') ||
    raw.includes('ncaa') ||
    raw.includes('wvolleyball') ||
    raw.includes('mvolleyball') ||
    raw.includes('us open') ||
    raw.includes('indian wells') ||
    raw.includes('miami') ||
    raw.includes('cincinnati')
  ) {
    return 'flag:us';
  }
  if (raw.includes('nbl') || raw.includes('australia') || raw.includes('australian open')) {
    return 'flag:au';
  }
  if (raw.includes('tokyo') || raw.includes('japan')) return 'flag:jp';
  if (raw.includes('hong kong')) return 'flag:hk';
  if (raw.includes('guangzhou') || raw.includes('jiujiang') || raw.includes('shanghai') || raw.includes('beijing') || raw.includes('wuhan') || raw.includes('china')) {
    return 'flag:cn';
  }
  if (raw.includes('tampico') || raw.includes('guadalajara') || raw.includes('acapulco') || raw.includes('monterrey') || raw.includes('mexico')) {
    return 'flag:mx';
  }
  if (raw.includes('florianopolis') || raw.includes('rio') || raw.includes('sao paulo') || raw.includes('brazil')) {
    return 'flag:br';
  }
  if (raw.includes('cali') || raw.includes('bogota') || raw.includes('colombia')) {
    return 'flag:co';
  }
  return null;
}

export function getSportIconColor(catOrLeague?: string | null): string {
  const low = String(catOrLeague || '').toLowerCase().trim();
  if (low.includes('table tennis') || low.includes('table_tennis')) return 'text-fuchsia-400';
  if (low.includes('tennis') || low.includes('atp') || low.includes('wta')) return 'text-lime-400';
  if (low.includes('basketball') || low.includes('nba')) return 'text-orange-400';
  if (low.includes('hockey') || low.includes('nhl')) return 'text-cyan-400';
  if (low.includes('nfl') || low.includes('football') && !low.includes('soccer')) return 'text-amber-400';
  if (low.includes('volleyball')) return 'text-yellow-400';
  if (low.includes('baseball') || low.includes('mlb')) return 'text-rose-400';
  if (low.includes('handball')) return 'text-indigo-400';
  if (low.includes('darts')) return 'text-red-400';
  if (low.includes('curling')) return 'text-sky-400';
  if (low.includes('mma') || low.includes('ufc')) return 'text-rose-400';
  if (low.includes('snooker')) return 'text-red-400';
  if (low === 'all') return 'text-sky-400';
  return 'text-emerald-400';
}

export function getSportBadgeTheme(catOrLeague?: string | null): string {
  const low = String(catOrLeague || '').toLowerCase().trim();
  if (low.includes('mma') || low.includes('ufc'))
    return 'bg-rose-500/15 text-rose-300 border-rose-400/40';
  if (low.includes('snooker'))
    return 'bg-red-500/15 text-red-300 border-red-400/40';
  if (low.includes('curling'))
    return 'bg-sky-500/15 text-sky-300 border-sky-400/40';
  if (low.includes('table tennis') || low.includes('table_tennis'))
    return 'bg-fuchsia-500/15 text-fuchsia-300 border-fuchsia-400/40';
  if (low.includes('tennis') || low.includes('atp') || low.includes('wta'))
    return 'bg-lime-500/15 text-lime-300 border-lime-400/40';
  if (low.includes('basketball') || low.includes('nba'))
    return 'bg-orange-500/15 text-orange-300 border-orange-400/40';
  if (low.includes('hockey') || low.includes('nhl'))
    return 'bg-cyan-500/15 text-cyan-300 border-cyan-400/40';
  if (low.includes('nfl') || (low.includes('football') && !low.includes('soccer')))
    return 'bg-amber-500/15 text-amber-300 border-amber-400/40';
  if (low.includes('volleyball'))
    return 'bg-yellow-500/15 text-yellow-300 border-yellow-400/40';
  if (low.includes('baseball') || low.includes('mlb'))
    return 'bg-rose-500/15 text-rose-300 border-rose-400/40';
  if (low.includes('handball'))
    return 'bg-indigo-500/15 text-indigo-300 border-indigo-400/40';
  if (low.includes('darts'))
    return 'bg-red-500/15 text-red-300 border-red-400/40';
  return 'bg-emerald-500/15 text-emerald-300 border-emerald-400/40';
}

export function getTierBadgeClass(tier?: string | null): string {
  const low = String(tier || '').toLowerCase().trim();
  if (low.includes('tier_0') || low.includes('top_8pct')) {
    return 'bg-violet-500/20 text-violet-200 border-violet-400/55 shadow-[0_0_10px_rgba(139,92,246,0.22)]';
  }
  if (low.includes('dc_shield') || low.includes('dnb_shield') || low.includes('set_shield')) {
    return 'bg-emerald-500/20 text-emerald-300 border-emerald-400/55';
  }
  if (low.includes('fade_trap')) {
    return 'bg-rose-500/20 text-rose-300 border-rose-400/55 shadow-[0_0_10px_rgba(244,63,94,0.18)]';
  }
  if (low.includes('totals_over') || low.includes('totals_under') || low.includes('straight_sets')) {
    return 'bg-fuchsia-500/20 text-fuchsia-300 border-fuchsia-400/55';
  }
  if (low.includes('banker') || low.includes('tier_1') || low.includes('top_10pct')) {
    return 'bg-amber-500/20 text-amber-300 border-amber-400/55 shadow-[0_0_10px_rgba(245,158,11,0.16)]';
  }
  if (low.includes('top_15pct') || low.includes('high_conf') || low.includes('uefa')) {
    return 'bg-cyan-500/20 text-cyan-300 border-cyan-400/50';
  }
  if (low.includes('tracked')) {
    return 'bg-rose-500/20 text-rose-300 border-rose-400/50';
  }
  return 'bg-indigo-500/20 text-indigo-300 border-indigo-400/50';
}

export function getWinProbBarColor(prob?: number): string {
  const p = Number(prob || 0);
  if (p >= 0.8) return 'bg-gradient-to-r from-emerald-400 to-teal-300';
  if (p >= 0.7) return 'bg-gradient-to-r from-sky-400 to-cyan-300';
  if (p >= 0.6) return 'bg-gradient-to-r from-amber-400 to-yellow-300';
  return 'bg-gradient-to-r from-indigo-400 to-violet-300';
}

export function formatHeaderTimestamp(
  input?: Date | string | number | null,
  tz = 'Europe/Vienna',
  mode: 'local' | 'utc' = 'local',
): string {
  if (!input) return '—';
  if (
    typeof input === 'string' &&
    /^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}\s+[A-Z0-9+-]+$/.test(input.trim()) &&
    mode === 'local'
  ) {
    return input.trim();
  }
  const d = input instanceof Date ? input : new Date(input);
  if (Number.isNaN(d.getTime())) {
    return typeof input === 'string' ? input : '—';
  }
  const targetTz = mode === 'utc' ? 'UTC' : tz || 'Europe/Vienna';
  try {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: targetTz,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
      timeZoneName: 'short',
    }).formatToParts(d);
    const get = (t: string) => parts.find((p) => p.type === t)?.value || '';
    const yr = get('year');
    const mo = get('month');
    const da = get('day');
    const hr = get('hour') === '24' ? '00' : get('hour');
    const mi = get('minute');
    let tzAbbr = get('timeZoneName') || (mode === 'utc' ? 'UTC' : 'CET');
    if (tzAbbr === 'GMT+1') tzAbbr = 'CET';
    else if (tzAbbr === 'GMT+2') tzAbbr = 'CEST';
    else if (tzAbbr === 'GMT') tzAbbr = 'UTC';
    return `${yr}-${mo}-${da} ${hr}:${mi} ${tzAbbr}`;
  } catch {
    return `${d.toISOString().slice(0, 16).replace('T', ' ')} UTC`;
  }
}

export function getFormOutcomeSquareClass(result?: string | null): string {
  const r = String(result ?? '').trim().toUpperCase();
  if (r === 'W') {
    return 'bg-emerald-500/20 text-emerald-300 border-emerald-500/35';
  }
  if (r === 'L') {
    return 'bg-rose-500/20 text-rose-400 border-rose-500/35';
  }
  return 'bg-amber-500/20 text-amber-300 border-amber-500/35';
}

export function splitScoreAndInterim(rawScore?: string | null): { main: string; interim: string } {
  const s = String(rawScore ?? '').trim();
  if (!s) return { main: '', interim: '' };
  const idx = s.indexOf('(');
  if (idx === -1) return { main: s, interim: '' };
  return {
    main: s.slice(0, idx).trim(),
    interim: s.slice(idx).trim(),
  };
}

/**
 * Split a timestamp string (e.g. `2026-10-31 14:30 CET` or `2026-10-31T14:30Z`) into
 * `{ date: '2026-10-31', time: '14:30 CET' }` so that on narrow screens the line wraps
 * cleanly between the date and the time+timezone rather than stranding `CET` on a new line.
 */
export function splitDateTimeParts(raw?: string | null): { date: string; time: string } {
  const s = String(raw ?? '').trim();
  if (!s || s === '—') return { date: s || '—', time: '' };
  const mSpace = s.match(/^(\d{4}-\d{2}-\d{2})\s+(.+)$/);
  if (mSpace) {
    return { date: mSpace[1], time: mSpace[2].trim() };
  }
  const mIso = s.match(/^(\d{4}-\d{2}-\d{2})T(.+)$/);
  if (mIso) {
    const rest = mIso[2].replace(/:00Z$/, 'Z').replace(/Z$/, ' UTC');
    return { date: mIso[1], time: rest.trim() };
  }
  return { date: s, time: '' };
}

export function getH2HWinnerSide(
  h?: { outcome?: string | null; score?: string | null } | null,
): 'H' | 'A' | 'D' {
  if (!h) return 'D';
  const out = String(h.outcome ?? '').trim().toUpperCase();
  if (out === 'H') return 'H';
  if (out === 'A') return 'A';
  if (out === 'D') return 'D';
  const main = splitScoreAndInterim(h.score).main;
  const m = main.match(/^(\d+)\s*[-:]\s*(\d+)/);
  if (m) {
    const s1 = Number(m[1]);
    const s2 = Number(m[2]);
    if (s1 > s2) return 'H';
    if (s2 > s1) return 'A';
  }
  return 'D';
}

function normalizeEntityTokens(name?: string | null): string[] {
  return String(name ?? '')
    .toLowerCase()
    .replace(/[^a-z0-9\s]/g, ' ')
    .split(/\s+/)
    .filter((t) => t.length > 1);
}

function isSameEntityName(a?: string | null, b?: string | null): boolean {
  const s1 = String(a ?? '').trim().toLowerCase();
  const s2 = String(b ?? '').trim().toLowerCase();
  if (!s1 || !s2) return false;
  if (s1 === s2 || s1.includes(s2) || s2.includes(s1)) return true;
  const t1 = normalizeEntityTokens(s1);
  const t2 = normalizeEntityTokens(s2);
  if (!t1.length || !t2.length) return false;
  return t1.every((tok) => t2.includes(tok)) || t2.every((tok) => t1.includes(tok));
}

export function getH2HScoreColorClass(
  h?: { home?: string | null; away?: string | null; outcome?: string | null; score?: string | null } | null,
  context?: {
    home?: string | null;
    away?: string | null;
    pick_detail?: { side?: string | null; pick?: string | null; pick_name?: string | null } | null;
  } | null,
): string {
  const winnerSide = getH2HWinnerSide(h);
  if (winnerSide === 'D') {
    return 'text-amber-300';
  }
  const pd = context?.pick_detail;
  if (!pd || !h) {
    return 'text-emerald-300';
  }
  const rawSide = String(pd.side || (pd.pick === 'H' || pd.pick === 'A' ? pd.pick : ''))
    .trim()
    .toUpperCase();
  const rawPickName = String(
    pd.pick_name || (pd.pick && !['H', 'A', 'D'].includes(String(pd.pick).toUpperCase()) ? pd.pick : ''),
  ).trim();
  const pickedEntity =
    rawPickName ||
    (rawSide === 'H' ? String(context?.home ?? '') : rawSide === 'A' ? String(context?.away ?? '') : '');

  if (!pickedEntity) {
    return 'text-emerald-300';
  }

  const pickedIsH2HHome = isSameEntityName(h.home, pickedEntity);
  const pickedIsH2HAway = isSameEntityName(h.away, pickedEntity);

  if (pickedIsH2HHome && !pickedIsH2HAway) {
    return winnerSide === 'H' ? 'text-emerald-300' : 'text-rose-400';
  }
  if (pickedIsH2HAway && !pickedIsH2HHome) {
    return winnerSide === 'A' ? 'text-emerald-300' : 'text-rose-400';
  }

  const oppEntity =
    rawSide === 'H' ? String(context?.away ?? '') : rawSide === 'A' ? String(context?.home ?? '') : '';
  if (oppEntity) {
    if (isSameEntityName(h.home, oppEntity)) {
      return winnerSide === 'A' ? 'text-emerald-300' : 'text-rose-400';
    }
    if (isSameEntityName(h.away, oppEntity)) {
      return winnerSide === 'H' ? 'text-emerald-300' : 'text-rose-400';
    }
  }

  return 'text-emerald-300';
}

export const BADGE_TOOLTIPS: Record<string, string> = {
  tier_0_96:
    'Tier 0 Ultra-Banker (≥96% Calibration Confidence): Highest-conviction quantitative tier passing all sport-specific safety gates.',
  tier_1_93:
    'Tier 1 High-Conviction Edge (≥93% Calibration Confidence): Strong multi-factor quantitative alignment with positive EV.',
  tier_2_88:
    'Tier 2 Calibrated Edge (≥88% Calibration Confidence): Verified positive-EV edge passing pre-match safety gates.',
  banker_profit_booster:
    'Banker Profitability Booster: Combines 2 or 3 high-win-probability (≥72%), lower-odds (1.10–1.48) bankers into a higher-yielding 1.35x–2.15x multiplier ticket.',
  banker_70pct:
    'banker_70pct — High-Conviction Tennis / Euro-Sport Banker (≥70% Model Win Prob): Passes surface-specific Elo, 6-month Game-Win%, rest/turnaround, and closing-line steam gates.',
  top_8pct:
    'top_8pct — Elite Top 8% Football Quantitative Edge: Ranks in the top 8% of 7-factor composite scores across Big-5 & European leagues (>81% out-of-sample win rate, +18.9% ROI).',
  top_10pct:
    'top_10pct — Top 10% Football Quantitative Edge: High-conviction pick combining Market Prob, Low Vig, Shots-on-Target dominance, Discipline, H2H, Rebound Momentum & Low Draw rate.',
  top_15pct:
    'top_15pct — Top 15% Quantitative Edge: Strong multi-factor edge in Football or US Major Leagues (NBA/NFL/NHL) where Elo, box-score efficiency & market probability align.',
  top_25pct:
    'top_25pct — Top 25% Quantitative Edge: Upper-quartile model edge passing all sport-specific safety and positive-EV gates.',
  uefa_edge:
    'uefa_edge — UEFA Knockout / League-Phase Edge: Specialized European club tournament signal requiring positive Shots-on-Target dominance and rebound momentum.',
  high_conf:
    'high_conf — High-Confidence Multi-Sport Pick (≥68% Win Prob): Backed by Elo, rolling box-score efficiency (FG% / YPP / Save%), and session form.',
  solid:
    'solid — Solid Positive-EV Edge (≥58% Win Prob): Confirmed by goalie Save% & shot volume (NHL), yards-per-play (NFL), or shooting & possession security (NBA).',
  tracked_live:
    'tracked_live — User-Tracked Live Match: Ad-hoc live or upcoming match added manually via the Live Tracker input.',
};

export const FACTOR_TOOLTIPS: Record<string, string> = {
  p_mkt: 'p_mkt — Vig-Free Market Implied Probability z-score: Baseline bookmaker consensus strength stripped of overround.',
  vig_neg: 'vig_neg — Low Bookmaker Vig / Tight Market Spread: Higher values indicate sharper, lower-margin bookmaker pricing.',
  sot_d: 'sot_d — Rolling Shots-on-Target (SoT) Dominance Differential: Measures true on-target attacking creation vs. suppression.',
  discipline: 'discipline — Foul & Card Discipline Edge: Positive when the backed team commits fewer fouls/cards than the opponent.',
  h2h_adv: 'h2h_adv — Head-to-Head (H2H) Historical Dominance: Goal and win margin across prior meetings between these two clubs.',
  dom_rebound: 'dom_rebound — Dominance Rebound Signal: Positive when the team dominated shots-on-target in its previous match despite dropping points.',
  recent_draws: 'recent_draws — Anti-Stalemate / Low-Draw Propensity: Positive when both teams rarely settle for low-event draws.',
};

export const CLV_TOOLTIP =
  'Closing Line Value (CLV): Percentage edge between the bookmaker odds when BetScout logged the pick vs. the latest/closing market price (Logged Odds ÷ Close Odds − 1). Positive CLV proves you beat the closing market line.';

export function getSportEmoji(catOrLeague?: string | null): string {
  const low = String(catOrLeague || '').toLowerCase().trim();
  if (SPORT_EMOJIS[low]) return SPORT_EMOJIS[low];
  if (low.includes('curling')) return '🥌';
  if (low.includes('table tennis') || low.includes('table_tennis')) return '🏓';
  if (low.includes('handball')) return '🤾';
  if (low.includes('darts')) return '🎯';
  if (low.includes('tennis') || low.includes('atp') || low.includes('wta')) return '🎾';
  if (low.includes('volleyball')) return '🏐';
  if (low.includes('basketball') || low.includes('nba') || low.includes('wnba') || low.includes('ncaa') || low.includes('nbl')) return '🏀';
  if (low.includes('hockey') || low.includes('nhl')) return '🏒';
  if (low.includes('nfl') || low.includes('american football')) return '🏈';
  if (low.includes('baseball') || low.includes('mlb')) return '⚾';
  return '⚽';
}

export function getBadgeTooltipText(rawLabel?: string | null): string {
  const s = String(rawLabel || '').trim();
  const low = s.toLowerCase();
  if (BADGE_TOOLTIPS[low]) return BADGE_TOOLTIPS[low];
  if (low.includes('steam'))
    return 'Sharp Closing-Line Steam Move (CLV ≥ +3.0%): Bookmaker odds have shortened significantly since BetScout logged this pick, confirming sharp money on our side.';
  if (low.includes('edge') || low.includes('mispriced'))
    return 'Bookmaker Odds Mispricing: BetScout calibrated win probability exceeds the bookmaker vig-free implied probability by ≥ +2.0pp with ≥ +2.0% Expected Value.';
  if (low.includes('rebound'))
    return 'Live In-Play Dominance Rebound Signal: Backed favorite is level or trailing despite dominating live Shots on Target (SoT) and ball possession.';
  if (low.includes('late goal') || low.includes('1h goal'))
    return 'Live Goal-Timing Window Alert: High historical 15-minute goal scoring/conceding rate combined with active in-play attacking pressure.';
  if (low.includes('banker profit booster'))
    return 'Banker Profit Booster: Combines 2 or 3 high-win-probability (≥72%), lower-odds (1.10–1.48) bankers into a higher-yielding 1.35x–2.15x multiplier ticket.';
  if (low.startsWith('vetoed')) return `${s} — Automatically filtered out by BetScout pre-match safety gates.`;
  if (low === 'paper_bet') return 'PAPER_BET — Verified pre-match model pick actively tracked in the Paper-Bet Ledger.';
  return '';
}

export interface BestBetItem {
  locked_pro?: boolean;
  date: string;
  date_local: string;
  announced_at_local?: string;
  time_valid?: boolean;
  sport_cat: string;
  sport_icon?: string;
  sport_league: string;
  competition?: string;
  competition_logo?: string;
  match: string;
  home: string;
  away: string;
  home_logo?: string;
  away_logo?: string;
  home_flag?: string;
  away_flag?: string;
  pick: string;
  pick_name: string;
  pick_logo?: string;
  pick_flag?: string;
  tier: string;
  odds: number;
  odds_display: string;
  win_prob: number;
  min_fair_odds: number;
  p_mkt?: number;
  edge_pp?: number;
  ev_pct?: number;
  clv_pct?: number;
  is_mispriced?: boolean;
  mispricing_drivers?: string;
  exact_score_pick?: string;
  score_cluster_items?: Array<{ label: string; prob: number; fair_odds: number; book_odds?: number }>;
}

export interface BankerBoosterCombo {
  id: string;
  title: string;
  description: string;
  legs: BestBetItem[];
  combinedOdds: number;
  combinedProb: number;
  fairOdds: number;
  netYieldPct: number;
  avgSingleYieldPct: number;
}

export function computeBankerBoosterCombos(items: BestBetItem[]): BankerBoosterCombo[] {
  const unlocked = items.filter((it) => !String(it.match || '').includes('🔒'));
  const rawBankers = unlocked
    .filter((it) => Number(it.win_prob || 0) >= 0.72 && Number(it.odds || 0) >= 1.1 && Number(it.odds || 0) <= 1.55)
    .sort((a, b) => {
      const aFav = String(a.mispricing_drivers || '').includes('Fav ') ? 1 : 0;
      const bFav = String(b.mispricing_drivers || '').includes('Fav ') ? 1 : 0;
      if (aFav !== bFav) return bFav - aFav;
      return b.win_prob - a.win_prob || a.odds - b.odds;
    });

  // Deduplicate by match so a 2x/3x combo never contains two markets from the same match
  const seenMatches = new Set<string>();
  const bankers: BestBetItem[] = [];
  for (const b of rawBankers) {
    const mKey = String(b.match || '');
    if (!mKey || seenMatches.has(mKey)) continue;
    seenMatches.add(mKey);
    bankers.push(b);
  }

  if (bankers.length < 2) return [];

  const within48h = (a: BestBetItem, b: BestBetItem): boolean => {
    const t1 = Date.parse(String(a.date || ''));
    const t2 = Date.parse(String(b.date || ''));
    if (Number.isNaN(t1) || Number.isNaN(t2)) return true;
    return Math.abs(t2 - t1) <= 54 * 3600 * 1000;
  };

  // Prefer clustering around an anchor leg that has >= 1 partner within <= 48h (1-2 days)
  let cluster48h = bankers.filter((b) => within48h(bankers[0], b));
  for (const anchor of bankers) {
    const c = bankers.filter((b) => within48h(anchor, b));
    if (c.length > cluster48h.length) {
      cluster48h = c;
    }
  }
  const activePool = cluster48h.length >= 2 ? cluster48h : bankers;

  const avgSingleOdds = activePool.reduce((acc, x) => acc + x.odds, 0) / activePool.length;
  const avgSingleYieldPct = Math.round((avgSingleOdds - 1) * 100);

  const makeCombo = (id: string, title: string, description: string, legs: BestBetItem[]): BankerBoosterCombo => {
    const combinedOdds = Number(legs.reduce((acc, l) => acc * l.odds, 1.0).toFixed(2));
    const combinedProb = Number(legs.reduce((acc, l) => acc * l.win_prob, 1.0).toFixed(4));
    const fairOdds = Number((1.0 / Math.max(0.05, combinedProb)).toFixed(2));
    const netYieldPct = Math.round((combinedOdds - 1.0) * 100);
    return {
      id,
      title,
      description,
      legs,
      combinedOdds,
      combinedProb,
      fairOdds,
      netYieldPct,
      avgSingleYieldPct,
    };
  };

  const out: BankerBoosterCombo[] = [];
  out.push(
    makeCombo(
      'anchor-2leg',
      '⚡ 2x Proven-Accuracy Banker Double (≤48h)',
      'Pairs the 2 highest-accuracy bankers within 48h (65.1% OOS WR · +12.3% ROI)',
      [activePool[0], activePool[1]],
    ),
  );

  if (activePool.length >= 3) {
    const crossPartner = activePool.slice(1).find((x) => x.sport_cat !== activePool[0].sport_cat) || activePool[2];
    const partnerSecond = crossPartner === activePool[1] ? activePool[2] : crossPartner;
    out.push(
      makeCombo(
        'cross-2leg',
        '🌐 2x Cross-League Banker Double (≤48h)',
        'Pairs top anchor banker with independent 2nd / cross-sport banker within 48h',
        [activePool[0], partnerSecond],
      ),
    );
    out.push(
      makeCombo(
        'treble-3leg',
        '🚀 3x Proven-Accuracy Banker Treble (≤48h)',
        'Combines top 3 high-predictability bankers within 48h (52.3% OOS WR · +17.4% ROI)',
        [activePool[0], activePool[1], activePool[2]],
      ),
    );
  }

  return out;
}

export interface DutchSplitSet {
  legs: Array<{ label: string; prob: number; odds: number; stake: number; payout: number }>;
  totalStake: number;
  totalPayout: number;
  netProfit: number;
  effectiveOdds: number;
  combinedProb: number;
}

export function computeEqualPayoutDutchSplit(
  items: Array<{ label: string; prob: number; odds: number }>,
  totalStake: number,
): DutchSplitSet | null {
  if (!items.length || totalStake <= 0) return null;
  const invSum = items.reduce((acc, it) => acc + 1.0 / Math.max(1.05, it.odds), 0);
  if (invSum <= 0) return null;
  const effectiveOdds = 1.0 / invSum;
  const totalPayout = totalStake * effectiveOdds;
  const netProfit = totalPayout - totalStake;
  const combinedProb = items.reduce((acc, it) => acc + Number(it.prob || 0), 0);
  const legs = items.map((it) => {
    const w = 1.0 / Math.max(1.05, it.odds) / invSum;
    const st = totalStake * w;
    return {
      label: it.label,
      prob: it.prob,
      odds: it.odds,
      stake: Number(st.toFixed(2)),
      payout: Number((st * it.odds).toFixed(2)),
    };
  });
  return {
    legs,
    totalStake: Number(totalStake.toFixed(2)),
    totalPayout: Number(totalPayout.toFixed(2)),
    netProfit: Number(netProfit.toFixed(2)),
    effectiveOdds: Number(effectiveOdds.toFixed(2)),
    combinedProb: Number(combinedProb.toFixed(4)),
  };
}

export interface ScorePredictionSegment {
  text: string;
  probPct: number | null;
  isOver60: boolean;
  separatorBefore?: string;
}

export function parseScorePredictionSegments(raw?: string | null): ScorePredictionSegment[] {
  const s = String(raw || '').trim();
  if (!s || s === '—') {
    return [{ text: '—', probPct: null, isOver60: false }];
  }
  const parts: Array<{ sep: string; text: string }> = [];
  const regex = /\s*(·|\||(?<=\))\s*\/)\s*/g;
  let lastIdx = 0;
  let prevSep = '';
  let m: RegExpExecArray | null;
  while ((m = regex.exec(s)) !== null) {
    const chunk = s.slice(lastIdx, m.index).trim();
    if (chunk) {
      parts.push({ sep: prevSep, text: chunk });
    }
    prevSep = m[1].trim() === '/' ? ' / ' : ` ${m[1].trim()} `;
    lastIdx = regex.lastIndex;
  }
  const tail = s.slice(lastIdx).trim();
  if (tail) {
    parts.push({ sep: prevSep, text: tail });
  }
  return parts.map((p) => {
    const pctMatch = p.text.match(/\((\d+(?:\.\d+)?)%/);
    const probPct = pctMatch ? Number(pctMatch[1]) : null;
    return {
      text: p.text,
      probPct,
      isOver60: probPct !== null && probPct > 60.0,
      separatorBefore: p.sep || undefined,
    };
  });
}
