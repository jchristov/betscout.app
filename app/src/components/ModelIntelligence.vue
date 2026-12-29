<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <p class="text-xs text-slate-400">
        Advisory and shadow only — nothing here changes published picks.
        <span v-if="report">Report {{ report.generated_at }} · model {{ report.model_version }}</span>
      </p>
      <button type="button" class="btn-mini" :disabled="loading" @click="load(true)">
        {{ loading ? 'Computing…' : 'Recompute' }}
      </button>
    </div>
    <p v-if="error" class="text-sm text-rose-400">{{ error }}</p>

    <template v-if="report">
      <ul v-if="report.alerts.length" class="space-y-1">
        <li
          v-for="a in report.alerts"
          :key="a.code + a.detail"
          class="rounded-lg border px-3 py-2 text-xs"
          :class="a.level === 'error' ? 'border-rose-500/60 text-rose-300' : 'border-amber-500/60 text-amber-300'"
        >
          <b>{{ a.code }}</b> — {{ a.detail }}
        </li>
      </ul>

      <section v-for="t in tables" :key="t.title" class="card-surface rounded-2xl p-4 overflow-x-auto">
        <h3 class="text-sm font-bold text-violet-300">{{ t.title }}</h3>
        <p v-if="t.note" class="text-[11px] text-slate-400 mb-2">{{ t.note }}</p>
        <table class="w-full border-collapse text-xs">
          <thead>
            <tr class="text-left text-[11px] uppercase text-slate-300 border-b border-slate-700">
              <th v-for="c in t.columns" :key="c" class="py-1.5 pr-3">{{ c }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, i) in t.rows" :key="i" class="border-b border-slate-800">
              <td v-for="(cell, j) in row" :key="j" class="py-1 pr-3 font-mono whitespace-nowrap">{{ cell }}</td>
            </tr>
          </tbody>
        </table>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { useBetscoutStore } from '../stores/betscoutStore';

const store = useBetscoutStore();
const report = ref<Record<string, any> | null>(null);
const loading = ref(false);
const error = ref('');

async function load(refresh = false) {
  loading.value = true;
  error.value = '';
  try {
    const res = await fetch(`/api/admin/intelligence${refresh ? '?refresh=1' : ''}`, { headers: store.getAuthHeaders(false) });
    if (!res.ok) throw new Error(res.status === 403 ? 'Admin sign-in required.' : `Request failed (${res.status}).`);
    report.value = await res.json();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
}

onMounted(() => load());

const num = (v: unknown, digits = 2) => (typeof v === 'number' ? v.toFixed(digits) : '—');
const signed = (v: unknown, digits = 2) => (typeof v === 'number' ? `${v >= 0 ? '+' : ''}${v.toFixed(digits)}` : '—');
const perf = (p: any) => [p.n, signed(p.profit_u), `${signed(p.roi_pct, 1)}%`];

const tables = computed(() => {
  const r = report.value;
  if (!r) return [];
  const a = r.audit;
  const segment = (title: string, data: Record<string, any>, note = '') => ({
    title,
    note,
    columns: ['Segment', 'Picks', 'Profit (u)', 'ROI', 'Brier', 'ECE'],
    rows: Object.entries(data).map(([k, v]) => [k, ...perf(v), num(v.brier, 3), num(v.ece, 3)]),
  });
  const bench = (b: any) => (b?.n ? `${num(b.model.brier, 4)} vs ${num(b.market.brier, 4)} (n=${b.n})` : '—');
  return [
    {
      title: 'Recorded ledger',
      note: 'Restored losses count in profit but have no stored probability, so calibration omits them.',
      columns: ['View', 'Picks', 'Profit (u)', 'ROI'],
      rows: [
        ['All results', ...perf(r.ledger.all_results)],
        ['Notified only', ...perf(r.ledger.notified)],
        ['Withdrawn (hypothetical)', ...perf(r.ledger.withdrawn)],
        ...Object.entries(r.ledger.by_price_source).map(([k, v]) => [`Singles · ${k}`, ...perf(v)]),
        ...Object.entries(r.ledger.combos_by_price_source).map(([k, v]) => [`Combos · ${k}`, ...perf(v)]),
      ],
    },
    {
      title: 'Calibration and market benchmark',
      note: 'Brier: lower is better. The benchmark compares the model with the bookmaker price on the same picks.',
      columns: ['Window', 'Picks', 'Profit (u)', 'ROI', 'Max DD', 'Predicted', 'Actual', 'Model vs market Brier'],
      rows: Object.entries(a.windows as Record<string, any>).map(([k, v]) => [
        k, ...perf(v), num(v.max_drawdown_u),
        num(v.calibration.mean_predicted, 3), num(v.calibration.win_rate, 3), bench(v.benchmark),
      ]),
    },
    segment('By month', a.by_month, 'Early months contain far fewer losses than a live record should; treat them with caution.'),
    segment('By sport', a.by_sport),
    segment('By market', a.by_market),
    {
      title: 'Market health (last 90 days, bookmaker prices)',
      note: 'Status is advisory; suspension is not applied automatically.',
      columns: ['Sport', 'Market', 'Picks', 'ROI', '90% lower bound', 'Status'],
      rows: r.market_health.map((m: any) => [m.sport, m.market, m.n, `${signed(m.roi_pct, 1)}%`, `${signed(m.roi_lower_90_pct, 1)}%`, m.status]),
    },
    {
      title: 'Portfolio limits backtest',
      note: `Open: ${r.portfolio.open.open_positions} positions, ${num(r.portfolio.open.open_stake_u)}u. Fixtures over 1.5u: ${
        Object.entries(r.portfolio.open.fixture_breaches).map(([k, v]) => `${k} (${v}u)`).join('; ') || 'none'
      }. Days over 5u: ${Object.entries(r.portfolio.open.day_breaches).map(([k, v]) => `${k} (${v}u)`).join('; ') || 'none'}.`,
      columns: ['Scenario', 'Taken', 'Skipped', 'Staked (u)', 'Profit (u)', 'ROI', 'Max DD'],
      rows: Object.entries(r.portfolio.backtest as Record<string, any>).map(([k, v]) => [
        k, v.taken, v.skipped, num(v.staked_u), signed(v.profit_u), `${signed(v.roi_pct, 1)}%`, num(v.max_drawdown_u),
      ]),
    },
    {
      title: 'Champion vs challengers',
      note: 'Backtest uses only results known when each pick was logged. Promotion needs ≥200 forward picks and a better ROI.',
      columns: ['Model', 'Backtest picks', 'Backtest ROI', 'Brier', 'Forward picks', 'Forward kept', 'Forward ROI'],
      rows: ['champion', 'market_blend', 'recalibrated'].map((name) => {
        const b = r.challengers.backtest[name] || {};
        const f = r.challengers.forward[name] || {};
        return [name, b.n ?? '—', `${signed(b.roi_pct, 1)}%`, num(b.brier ?? b.benchmark?.model?.brier, 4),
          f.n ?? '—', f.kept ?? '—', f.n ? `${signed(f.challenger_roi_pct, 1)}%` : '—'];
      }),
    },
    {
      title: 'Feature test against the market (walk-forward)',
      note: 'Elo, rest, form, streak and experience added to the bookmaker price. Used only if the 95% interval of the improvement is above 0.',
      columns: ['Sport', 'Test matches', 'Market log loss', 'With features', '95% CI', 'Adds information', 'Sim ROI'],
      rows: Object.entries(r.features as Record<string, any>).map(([k, v]) => [
        k, v.test_matches, num(v.market_log_loss, 4), num(v.with_features_log_loss, 4),
        `[${signed(v.improvement_ci95[0], 4)}, ${signed(v.improvement_ci95[1], 4)}]`,
        v.adds_information ? 'yes' : 'no', `${signed(v.sim_roi_pct, 1)}% (${v.sim_bets})`,
      ]),
    },
  ];
});
</script>
