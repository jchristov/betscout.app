<template>
  <div class="min-h-screen px-3 sm:px-6 py-4 sm:py-5 pb-6 text-xs text-slate-100 max-w-[1600px] mx-auto w-full relative overflow-x-hidden">
    <!-- Ambient Background Glow Orbs for Frosted Glass Refraction -->
    <div
      class="pointer-events-none fixed -top-28 left-1/5 w-[480px] h-[300px] rounded-full bg-sky-500/14 blur-[130px] -z-10"
    ></div>
    <div
      class="pointer-events-none fixed top-56 right-1/6 w-[440px] h-[280px] rounded-full bg-emerald-500/12 blur-[130px] -z-10"
    ></div>
    <div
      class="pointer-events-none fixed bottom-16 left-1/3 w-[440px] h-[280px] rounded-full bg-violet-500/10 blur-[140px] -z-10"
    ></div>

    <!-- Top Indeterminate Progress Bar -->
    <div v-if="store.loading || store.actionBusy" class="fixed top-0 left-0 right-0 h-1 z-50 bg-sky-500/20 overflow-hidden">
      <div class="h-full w-1/3 bg-gradient-to-r from-sky-400 via-emerald-400 to-sky-400 animate-pulse"></div>
    </div>

    <!-- Offline / Pending Sync Banner (PWA Offline Support) -->
    <div
      v-if="store.isOffline || store.pendingOfflineQueueCount > 0"
      class="card-surface flex flex-wrap items-center justify-between gap-2 rounded-xl px-4 py-2.5 mb-3 border border-amber-400/50"
    >
      <div class="flex items-center gap-2 text-amber-200">
        <Icon icon="fa6-solid:wifi" class="w-4 h-4 text-amber-400 shrink-0" />
        <span>
          <b v-if="store.isOffline">Offline PWA Mode Active:</b>
          <b v-else>Local Storage Queue Ready:</b>
          Showing locally cached snapshot ({{ store.lastLocalCacheTime || 'Saved' }}).
          <template v-if="store.pendingOfflineQueueCount > 0">
            <b>{{ store.pendingOfflineQueueCount }}</b> action(s) queued for automatic sync.
          </template>
        </span>
      </div>
      <div v-if="!store.isOffline && store.pendingOfflineQueueCount > 0" class="flex items-center gap-1.5">
        <button
          type="button"
          class="btn-press inline-flex items-center gap-1.5 px-3 py-1 rounded-lg text-[11px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-400/50"
          @click="store.flushOfflineQueue()"
        >
          <Icon icon="fa6-solid:arrows-rotate" class="w-3.5 h-3.5" />
          <span>Sync Queued Changes Now</span>
        </button>
        <button
          type="button"
          class="btn-press inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] font-bold bg-slate-900/90 text-slate-300 border border-slate-700 hover:text-white"
          title="Dismiss queued action"
          @click="store.clearOfflineQueue()"
        >
          <Icon icon="fa6-solid:xmark" class="w-3 h-3" />
          <span>Dismiss</span>
        </button>
      </div>
    </div>

    <!-- Main Dashboard Header -->
    <header class="card-surface flex items-start gap-2.5 sm:gap-3.5 rounded-2xl px-3 sm:px-4 py-3 sm:py-3.5 mb-3.5">
      <router-link
        to="/"
        class="w-[38px] h-[38px] sm:w-[42px] sm:h-[42px] flex items-center justify-center shrink-0 mt-0.5 rounded-xl ring-1 ring-white/15 shadow-[0_0_16px_rgba(56,189,248,0.22)] hover:scale-105 transition-transform"
        title="Back to BetScout Home & Membership Plans"
      >
        <img src="/betscout-logo.svg?v=7.3" width="42" height="42" alt="BetScout" />
      </router-link>

      <div class="flex-1 min-w-0 flex flex-col gap-2">
        <!-- Top Row -->
        <div class="flex flex-wrap justify-between items-start gap-2">
          <div class="flex flex-col gap-0.5">
            <div class="flex items-center gap-2">
              <h1 class="m-0 text-lg sm:text-xl font-extrabold tracking-tight leading-none whitespace-nowrap">
                <span class="text-white">Bet</span><span class="text-emerald-400">Scout</span>
              </h1>
              <span
                class="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-400/50 whitespace-nowrap"
              >
                <Icon icon="fa6-solid:bolt" class="w-3 h-3 text-emerald-400" />
                <span>LIVE AI</span>
              </span>
            </div>
            <span class="text-[11px] sm:text-xs text-slate-300 font-medium">
              Sports Edge, Exact-Score &amp; Paper-Betting Intelligence
            </span>
          </div>

          <div class="flex flex-wrap items-center justify-end gap-1.5 text-[11px] text-slate-300 ml-auto self-start tabular-nums">
            <span class="inline-flex items-center gap-1.5 bg-slate-900/80 border border-slate-700/80 rounded-lg px-2 py-0.5">
              <Icon icon="fa6-solid:clock" class="w-3 h-3 text-sky-400 shrink-0" />
              <span class="inline-flex flex-wrap items-baseline gap-x-1">
                <span>Updated:</span>
                <b class="text-white whitespace-nowrap">{{ splitDateTimeParts(store.generatedAtLocal).date }}</b>
                <b
                  v-if="splitDateTimeParts(store.generatedAtLocal).time"
                  class="text-white whitespace-nowrap"
                >{{ splitDateTimeParts(store.generatedAtLocal).time }}</b>
              </span>
            </span>
            <span class="hidden md:inline-flex items-center gap-1.5 bg-slate-900/80 border border-slate-700/80 rounded-lg px-2.5 py-0.5">
              <Icon icon="fa6-solid:circle-check" class="w-3 h-3 text-emerald-400" />
              <span><b class="text-white">{{ store.totalMatches.toLocaleString() }}</b> Verified Matches</span>
            </span>
            <span
              v-if="store.lastLocalCacheTime"
              class="hidden lg:inline-flex items-center gap-1.5 bg-slate-900/80 border border-slate-700/80 rounded-lg px-2.5 py-0.5"
              title="Snapshot & filter preferences are automatically persisted in browser LocalStorage for instant offline PWA access."
            >
              <Icon icon="fa6-solid:database" class="w-3 h-3 text-cyan-400" />
              <span>Local Cache: <b class="text-cyan-300">{{ store.lastLocalCacheTime }}</b></span>
            </span>
            <span
              class="inline-flex items-center gap-1.5 bg-slate-900/90 border border-slate-700/80 rounded-full px-2 sm:px-2.5 py-0.5 text-[11px]"
            >
              <span
                class="w-2 h-2 rounded-full shrink-0"
                :class="
                  store.streamStatus === 'online'
                    ? 'bg-emerald-400 shadow-[0_0_8px_#34d399]'
                    : store.streamStatus === 'offline'
                      ? 'bg-rose-400'
                      : 'bg-amber-400'
                "
              ></span>
              <span class="hidden sm:inline">
                {{
                  store.streamStatus === 'online'
                    ? 'Connected'
                    : store.streamStatus === 'offline'
                      ? 'Offline Cached'
                      : 'Reconnecting...'
                }}
              </span>
            </span>
          </div>
        </div>

        <!-- Bottom Action Row (Icon-only on small screens so Left + Right groups fit on a single row!) -->
        <div class="flex flex-nowrap sm:flex-wrap justify-between items-center gap-1.5 sm:gap-2 w-full overflow-x-auto no-scrollbar">
          <!-- Admin Action Buttons -->
          <div v-if="store.isAdmin" class="flex flex-nowrap items-center gap-1 sm:gap-1.5 shrink-0">
            <button
              type="button"
              :disabled="store.actionBusy"
              title="Sync &amp; Settle"
              aria-label="Sync &amp; Settle"
              class="btn-press inline-flex items-center justify-center gap-1.5 h-8 w-8 sm:w-auto sm:min-h-[34px] sm:px-3 py-1 rounded-lg text-[11.5px] font-bold bg-sky-500/20 text-sky-300 border border-sky-400/50 hover:bg-sky-500/30 disabled:opacity-50 shrink-0"
              @click="store.syncAndSettle(false)"
            >
              <Icon icon="fa6-solid:arrows-rotate" class="w-3.5 h-3.5 shrink-0" :class="store.actionBusy ? 'animate-spin' : ''" />
              <span class="hidden sm:inline">Sync &amp; Settle</span>
            </button>
            <button
              type="button"
              :disabled="store.actionBusy"
              title="Rescan Live"
              aria-label="Rescan Live"
              class="btn-press inline-flex items-center justify-center gap-1.5 h-8 w-8 sm:w-auto sm:min-h-[34px] sm:px-3 py-1 rounded-lg text-[11.5px] font-bold bg-amber-500/15 text-amber-300 border border-amber-400/45 hover:bg-amber-500/25 disabled:opacity-50 shrink-0"
              @click="store.syncAndSettle(true)"
            >
              <Icon icon="fa6-solid:bolt" class="w-3.5 h-3.5 text-amber-400 shrink-0" />
              <span class="hidden sm:inline">Rescan Live</span>
            </button>
            <button
              type="button"
              :disabled="store.actionBusy"
              title="Full Pipeline"
              aria-label="Full Pipeline"
              class="btn-press inline-flex items-center justify-center gap-1.5 h-8 w-8 sm:w-auto sm:min-h-[34px] sm:px-3 py-1 rounded-lg text-[11.5px] font-bold bg-emerald-500/15 text-emerald-300 border border-emerald-400/45 hover:bg-emerald-500/25 disabled:opacity-50 shrink-0"
              @click="store.runFullPipeline()"
            >
              <Icon icon="fa6-solid:rocket" class="w-3.5 h-3.5 text-emerald-400 shrink-0" />
              <span class="hidden sm:inline">Full Pipeline</span>
            </button>
          </div>

          <!-- Guest / Pro Banner when not Admin -->
          <div
            v-else
            class="inline-flex flex-wrap items-center gap-1.5 sm:gap-2 bg-sky-500/15 border border-sky-400/40 rounded-xl px-2.5 sm:px-3 py-1 text-[11px] sm:text-[11.5px]"
          >
            <span
              class="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10px] font-bold"
              :class="
                store.isPro
                  ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-400/50'
                  : 'bg-amber-500/20 text-amber-300 border border-amber-400/50'
              "
            >
              <Icon :icon="store.isPro ? 'fa6-solid:lock-open' : 'fa6-solid:lock'" class="w-3 h-3" />
              <span>{{ store.isPro ? 'PRO' : 'GUEST' }}</span>
            </span>
            <span v-if="store.isPro" class="hidden sm:inline text-slate-200">
              Signed in as <b>{{ store.userEmail || 'Pro Member' }}</b> · Real-time picks, exact-score targets &amp; SSE
              feed active.
            </span>
            <span v-else class="hidden sm:inline text-slate-200">
              Active picks, exact-score targets &amp; 2-leg combos are reserved for <b>BetScout Pro</b> members.
            </span>
            <button
              v-if="!store.userEmail"
              type="button"
              class="text-sky-300 font-bold hover:underline"
              @click="store.triggerSignInOut()"
            >
              Sign In
            </button>
            <span class="text-slate-500">·</span>
            <router-link to="/#pricing" class="inline-flex items-center gap-1 text-emerald-300 font-bold hover:underline">
              <span>Plans</span>
              <Icon icon="fa6-solid:arrow-right" class="w-3 h-3" />
            </router-link>
          </div>

          <!-- Right Controls -->
          <div class="flex flex-nowrap items-center gap-1 sm:gap-1.5 ml-auto shrink-0">
            <button
              v-if="store.canInstallPwa"
              type="button"
              title="Install App"
              aria-label="Install App"
              class="btn-press h-8 w-8 sm:w-auto sm:min-h-[34px] inline-flex items-center justify-center gap-1.5 sm:px-3 py-1 rounded-lg text-[11.5px] font-bold bg-violet-500/20 text-violet-200 border border-violet-400/50 shrink-0"
              @click="store.promptPwaInstall()"
            >
              <Icon icon="fa6-solid:mobile-screen-button" class="w-3.5 h-3.5 text-violet-300 shrink-0" />
              <span class="hidden sm:inline">Install App</span>
            </button>
            <router-link
              to="/"
              title="Home &amp; Plans"
              aria-label="Home &amp; Plans"
              class="btn-press h-8 w-8 sm:w-auto sm:min-h-[34px] inline-flex items-center justify-center gap-1.5 sm:px-3 py-1 rounded-lg text-[11.5px] font-semibold bg-slate-900/90 text-slate-200 border border-slate-700 hover:border-sky-400 no-underline shrink-0"
            >
              <Icon icon="fa6-solid:house" class="w-3.5 h-3.5 text-sky-400 shrink-0" />
              <span class="hidden sm:inline">Home &amp; Plans</span>
            </router-link>
            <button
              v-if="store.firebaseAuthCfg?.enabled"
              type="button"
              :title="store.userEmail ? `${store.userEmail} (${store.isAdmin ? 'Admin' : 'Pro'})` : 'Sign In'"
              :aria-label="store.userEmail ? `${store.userEmail} (${store.isAdmin ? 'Admin' : 'Pro'})` : 'Sign In'"
              class="btn-press inline-flex items-center justify-center gap-1.5 h-8 w-8 sm:w-auto sm:min-h-[34px] sm:px-3 py-1 rounded-lg text-[11.5px] font-semibold border shrink-0"
              :class="
                store.userEmail
                  ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50'
                  : 'bg-sky-500/20 text-sky-300 border-sky-400/50'
              "
              @click="store.triggerSignInOut()"
            >
              <Icon :icon="store.userEmail ? 'fa6-solid:lock-open' : 'fa6-solid:lock'" class="w-3.5 h-3.5 shrink-0" />
              <span class="hidden sm:inline">
                {{
                  store.userEmail
                    ? `${store.userEmail.split('@')[0]} (${store.isAdmin ? 'Admin' : 'Pro'})`
                    : 'Sign In'
                }}
              </span>
            </button>
            <button
              v-if="store.isAdmin"
              type="button"
              title="Share Picks"
              aria-label="Share Picks"
              class="btn-press inline-flex items-center justify-center gap-1.5 h-8 w-8 sm:w-auto sm:min-h-[34px] sm:px-3 py-1 rounded-lg text-[11.5px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-400/50 hover:bg-emerald-500/30 shrink-0"
              @click="openShareSlateModal()"
            >
              <Icon icon="fa6-solid:share-nodes" class="w-3.5 h-3.5 shrink-0" />
              <span class="hidden sm:inline">Share Picks</span>
            </button>
            <button
              type="button"
              title="Acronyms &amp; Glossary"
              aria-label="Acronyms &amp; Glossary"
              class="btn-press inline-flex items-center justify-center gap-1.5 h-8 w-8 sm:w-auto sm:min-h-[34px] sm:px-3 py-1 rounded-lg text-[11.5px] font-semibold bg-slate-900/90 text-sky-300 border border-slate-700 hover:border-sky-400 shrink-0"
              @click="glossaryModalOpen = true"
            >
              <Icon icon="fa6-solid:circle-question" class="w-3.5 h-3.5 text-sky-400 shrink-0" />
              <span class="hidden sm:inline">Glossary</span>
            </button>
            <button
              type="button"
              title="Settings"
              aria-label="Settings"
              class="btn-press inline-flex items-center justify-center gap-1.5 h-8 w-8 sm:w-auto sm:min-h-[34px] sm:px-3 py-1 rounded-lg text-[11.5px] font-semibold bg-slate-900/90 text-slate-200 border border-slate-700 hover:border-sky-400 shrink-0"
              @click="openSettingsModal()"
            >
              <Icon icon="fa6-solid:gear" class="w-3.5 h-3.5 text-slate-300 shrink-0" />
              <span class="hidden sm:inline">Settings</span>
            </button>
          </div>
        </div>
      </div>
    </header>

    <!-- Action Progress Banner -->
    <div
      v-if="store.actionBusy"
      class="card-surface flex items-center gap-3 border border-sky-400/55 rounded-xl px-4 py-2.5 mb-3.5"
    >
      <span class="w-3.5 h-3.5 rounded-full border-2 border-sky-400 border-t-transparent animate-spin"></span>
      <b class="text-sky-300">{{ store.actionProgressText }}</b>
    </div>

    <!-- 5-Tile KPI Bento Strip (Color-Coded Top Accents + Frosted Glass) -->
    <section class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 mb-3.5">
      <div
        class="card-surface border-t-2 border-t-emerald-400 rounded-xl px-3.5 py-3"
        title="Settled Win Rate & Exact-Score Accuracy across all graded paper-bets in the prospective ledger."
      >
        <span class="inline-flex items-center gap-1.5 text-[10.5px] font-bold uppercase tracking-wider text-emerald-300">
          <Icon icon="fa6-solid:trophy" class="w-3.5 h-3.5 text-emerald-400" />
          <span>Settled Win Rate</span>
        </span>
        <b class="block text-lg font-mono tabular-nums mt-0.5 whitespace-nowrap">
          <span class="text-emerald-400">{{ settledWins }}W</span> –
          <span class="text-rose-400">{{ settledLosses }}L</span>
          (<span class="text-emerald-300">{{ winRatePct.toFixed(1) }}%</span>)
        </b>
        <small class="block text-[10.5px] text-slate-300 mt-1 truncate tabular-nums">
          {{ settledCount }} Graded ·
          <span
            class="cursor-help text-sky-300"
            title="Exact Score / Cluster Hit Rate: Share of graded matches where the final score landed inside BetScout's pre-match projected exact-score or set-score cluster."
          >
            Score Hits: {{ store.paperLedger?.exact_score_hits || 0 }}/{{ store.paperLedger?.exact_score_graded || 0 }}
            ({{ Number(store.paperLedger?.exact_score_hit_rate_pct || 0).toFixed(0) }}%)
          </span>
        </small>
      </div>

      <div
        class="card-surface border-t-2 border-t-cyan-400 rounded-xl px-3.5 py-3"
        title="Realized Flat-Unit Profit (1.00u per pick), Euro Profit at your selected 1u stake, and Return on Investment (ROI%) across all settled bets."
      >
        <span class="inline-flex items-center gap-1.5 text-[10.5px] font-bold uppercase tracking-wider text-cyan-300">
          <Icon icon="fa6-solid:chart-line" class="w-3.5 h-3.5 text-cyan-400" />
          <span>Realized Profit / ROI</span>
        </span>
        <b
          class="block text-lg font-mono tabular-nums mt-0.5 whitespace-nowrap"
          :class="profitU >= 0 ? 'text-cyan-300' : 'text-rose-400'"
        >
          {{ profitU >= 0 ? '+' : '' }}{{ profitU.toFixed(2) }}u
          <span class="text-emerald-300 text-sm">({{ formatEuroSigned(profitU * store.unitStakeEur) }})</span>
        </b>
        <small class="block text-[10.5px] text-slate-300 mt-1 truncate tabular-nums">
          <span>ROI: <b class="text-cyan-300">{{ roiPct >= 0 ? '+' : '' }}{{ roiPct.toFixed(1) }}%</b></span>
          ·
          <span
            class="cursor-help"
            title="Quarter-Kelly Bankroll Growth (¼-Kelly): Compounded percentage bankroll growth using optimal ¼-Kelly fractional staking."
          >
            ¼-Kelly:
            <b class="text-emerald-300">+{{ Number(store.paperLedger?.kelly_growth_pct || 0).toFixed(1) }}%</b>
          </span>
          ·
          <span class="cursor-help" :title="CLV_TOOLTIP">
            CLV:
            <b :class="meanClv >= 0 ? 'text-emerald-300' : 'text-rose-400'">
              {{ meanClv >= 0 ? '+' : '' }}{{ meanClv.toFixed(2) }}%
            </b>
          </span>
        </small>
      </div>

      <div
        class="card-surface border-t-2 border-t-sky-400 rounded-xl px-3.5 py-3"
        title="Total Upcoming & Live Qualifying Picks passing all sport-specific safety gates."
      >
        <span class="inline-flex items-center gap-1.5 text-[10.5px] font-bold uppercase tracking-wider text-sky-300">
          <Icon icon="fa6-solid:layer-group" class="w-3.5 h-3.5 text-sky-400" />
          <span>Total Active Picks</span>
        </span>
        <b class="block text-lg font-mono tabular-nums text-white mt-0.5 whitespace-nowrap">
          {{ store.activeBestBets.length }} Picks
        </b>
        <div
          class="flex flex-wrap items-center gap-1 text-[10.5px] mt-1 font-mono tabular-nums"
          :title="store.activeSportsBreakdown"
        >
          <template v-if="store.activeSportsCounts.length">
            <span
              v-for="sp in store.activeSportsCounts"
              :key="sp.cat"
              class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded border text-[10px] font-bold"
              :class="getSportBadgeTheme(sp.cat)"
            >
              <Icon :icon="sp.icon" class="w-3 h-3" />
              <span>{{ sp.count }}</span>
            </span>
          </template>
          <span v-else class="text-slate-300">{{ store.activeSportsBreakdown }}</span>
        </div>
      </div>

      <div
        class="card-surface border-t-2 border-t-rose-400 rounded-xl px-3.5 py-3"
        title="Currently in-play matches (streaming every 6s via live match telemetry) and pending pre-match bets in the ledger."
      >
        <span class="inline-flex items-center gap-1.5 text-[10.5px] font-bold uppercase tracking-wider text-rose-300">
          <Icon icon="fa6-solid:tower-broadcast" class="w-3.5 h-3.5 text-rose-400" />
          <span>Live &amp; Pending Ledger</span>
        </span>
        <b class="flex items-center gap-2 text-lg font-mono tabular-nums mt-0.5 whitespace-nowrap">
          <span
            class="inline-flex items-center gap-2"
            :class="store.liveBets.length > 0 ? 'text-emerald-300' : 'text-slate-200'"
          >
            <span :class="store.liveBets.length > 0 ? 'live-blink-dot' : 'live-dot-idle'"></span>
            <span>{{ store.liveBets.length }} Live</span>
          </span>
          <span class="text-slate-500">·</span>
          <span class="inline-flex items-center gap-1 text-amber-300">
            <Icon icon="fa6-solid:clock" class="w-3.5 h-3.5 text-amber-400" />
            <span>{{ store.pendingBets.length }}</span>
          </span>
        </b>
        <small class="flex items-center gap-2 text-[10.5px] text-slate-300 mt-1 truncate tabular-nums">
          <span class="inline-flex items-center gap-1 text-sky-300">
            <Icon icon="fa6-solid:link" class="w-3 h-3 text-sky-400" />
            <span>{{ store.recommendedDoubles.length }} Combos</span>
          </span>
          <span>·</span>
          <span class="inline-flex items-center gap-1" :class="store.vetoedBets > 0 ? 'text-rose-400 font-bold' : ''">
            <Icon icon="fa6-solid:shield-halved" class="w-3 h-3" />
            <span>{{ store.vetoedBets }} Vetoes</span>
          </span>
        </small>
      </div>

      <div
        class="card-surface border-t-2 border-t-violet-400 rounded-xl px-3.5 py-3"
        title="Number of picks currently visible after applying your Sport, Market, Day, Min Odds, Min Prob, and Search filters."
      >
        <span class="inline-flex items-center gap-1.5 text-[10.5px] font-bold uppercase tracking-wider text-violet-300">
          <Icon icon="fa6-solid:wand-magic-sparkles" class="w-3.5 h-3.5 text-violet-400" />
          <span>Filtered Best Bets (&gt;{{ store.minOdds.toFixed(2) }} · &ge;{{ Math.round(store.minProb * 100) }}%)</span>
        </span>
        <b class="block text-lg font-mono tabular-nums text-violet-200 mt-0.5 whitespace-nowrap">
          {{ store.visibleBestBets.length }} Visible
        </b>
        <small class="flex items-center gap-1.5 text-[10.5px] text-slate-300 mt-1 truncate tabular-nums">
          <span class="text-emerald-300 font-bold">{{ store.mispricedBets.length }} Mispriced</span>
          <span>·</span>
          <span>{{ store.totalMatches.toLocaleString() }} Matches</span>
        </small>
      </div>
    </section>

    <!-- Color-Coded Filter Bar -->
    <div class="card-surface flex flex-col gap-2.5 rounded-xl px-3.5 py-2.5 mb-3 text-[11.5px]">
      <!-- Row 1: Sport Filters -->
      <div class="flex flex-wrap items-center gap-2">
        <b class="text-slate-200">Sport:</b>
        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="(label, key) in SPORT_CLEAN_LABELS"
            :key="key"
            type="button"
            class="btn-press inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-bold border whitespace-nowrap"
            :class="
              store.sportFilter === key
                ? getSportBadgeTheme(key) + ' shadow-[0_0_12px_rgba(56,189,248,0.2)]'
                : 'bg-slate-900/80 border-slate-700/80 text-slate-300 hover:text-white hover:border-slate-500'
            "
            @click="store.sportFilter = key"
          >
            <Icon
              :icon="SPORT_ICONIFY_NAMES[key] || 'fa6-solid:globe'"
              class="w-3.5 h-3.5 shrink-0"
              :class="store.sportFilter === key ? '' : getSportIconColor(key)"
            />
            <span>{{ label }}</span>
          </button>
        </div>
      </div>

      <!-- Row 2: Market Filters (Left-Aligned) -->
      <div class="flex flex-wrap items-center gap-2 pt-2 border-t border-slate-800/70">
        <b class="text-slate-200">Market:</b>
        <div class="flex flex-wrap items-center gap-1.5">
          <button
            v-for="mOpt in [
              { id: 'all', label: 'All' },
              { id: 'moneyline', label: 'ML / 1X2' },
              { id: 'shield', label: 'Double Chance & Handicap (1X/X2, DNB, +1.5, +7.5)' },
              { id: 'totals', label: 'Totals (O/U, TDs, FGs, Sets)' },
              { id: 'fade', label: 'Fade Traps' },
              { id: 'secondary', label: 'Secondary' },
            ]"
            :key="mOpt.id"
            type="button"
            class="btn-press px-2.5 py-1 rounded-full text-[11px] font-bold border whitespace-nowrap"
            :class="
              store.marketFilter === mOpt.id
                ? 'bg-emerald-500/20 border-emerald-400 text-emerald-300'
                : 'bg-slate-900/80 border-slate-700/80 text-slate-300 hover:text-white'
            "
            @click="store.marketFilter = mOpt.id as any"
          >
            {{ mOpt.label }}
          </button>
          <button
            type="button"
            class="btn-press px-2.5 py-1 rounded-full text-[11px] font-bold border border-sky-400/50 bg-sky-500/15 text-sky-300 hover:text-white inline-flex items-center gap-1 whitespace-nowrap"
            title="Open Acronyms &amp; Market Glossary"
            @click="glossaryModalOpen = true"
          >
            <Icon icon="fa6-solid:circle-question" class="w-3 h-3" />
            <span>Glossary</span>
          </button>
        </div>
      </div>

      <!-- Row 3: Day Filters + Min Odds, Min Prob, Search & Analyze Match / Team -->
      <div class="flex flex-wrap items-center gap-2.5 pt-2 border-t border-slate-800/70">
        <b class="text-slate-200">Day:</b>
        <div class="flex flex-wrap gap-1.5">
          <button
            type="button"
            class="btn-press px-2.5 py-1 rounded-full text-[11px] font-bold border tabular-nums"
            :class="
              store.dayFilter === 'all'
                ? 'bg-sky-500/20 border-sky-400 text-sky-300'
                : 'bg-slate-900/80 border-slate-700/80 text-slate-300'
            "
            @click="store.dayFilter = 'all'"
          >
            All Days ({{ store.activeBestBets.length }})
          </button>
          <button
            v-for="dObj in store.availableDays"
            :key="dObj.day"
            type="button"
            class="btn-press px-2.5 py-1 rounded-full text-[11px] font-bold border tabular-nums"
            :class="
              store.dayFilter === dObj.day
                ? 'bg-sky-500/20 border-sky-400 text-sky-300'
                : 'bg-slate-900/80 border-slate-700/80 text-slate-300'
            "
            @click="store.dayFilter = dObj.day"
          >
            {{ dObj.day }} ({{ dObj.count }})
          </button>
        </div>

        <div class="flex flex-wrap items-center gap-2 ml-auto w-full sm:w-auto pt-1 sm:pt-0">
          <b class="text-slate-200">Min Odds:</b>
          <input
            v-model.number="store.minOdds"
            type="range"
            min="1.05"
            max="2.00"
            step="0.05"
            class="w-20 sm:w-24 accent-sky-400 cursor-pointer"
          />
          <span class="font-mono tabular-nums text-amber-300">
            &gt;<b>{{ store.minOdds.toFixed(2) }}</b>
          </span>
          <b class="text-slate-200 ml-1">Min Prob:</b>
          <input
            v-model.number="store.minProb"
            type="range"
            min="0.50"
            max="0.95"
            step="0.01"
            class="w-20 sm:w-24 accent-emerald-400 cursor-pointer"
          />
          <span class="font-mono tabular-nums text-emerald-300">
            &ge;<b>{{ Math.round(store.minProb * 100) }}%</b>
          </span>
          <span class="inline-flex items-center gap-1 bg-slate-900/90 border border-slate-700 rounded-lg px-2 py-0.5 text-[11px]" title="1 Unit Stake (€) — scales Euro profit in KPI cards, Best Bets, and Settled Ledger">
            <b class="text-slate-300">1u:</b>
            <span class="text-amber-300 font-bold">€</span>
            <input
              v-model.number="store.unitStakeEur"
              type="number"
              min="1"
              max="5000"
              step="5"
              class="w-12 bg-transparent text-amber-300 font-mono font-bold text-[11.5px] focus:outline-none text-right"
            />
          </span>
          <input
            v-model="store.searchQuery"
            type="search"
            placeholder="Search team, player, league..."
            class="bg-slate-900/90 text-white border border-slate-700 rounded-lg px-2.5 py-1 text-[11.5px] flex-1 sm:min-w-[160px]"
          />
          <button
            type="button"
            class="btn-press inline-flex items-center gap-1.5 min-h-[32px] px-2.5 py-1 rounded-lg text-[11.5px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-400/50 hover:bg-emerald-500/30"
            @click="openAnalyzerModal('matchup')"
          >
            <Icon icon="fa6-solid:magnifying-glass" class="w-3.5 h-3.5 shrink-0" />
            <span>Analyze Match</span>
          </button>
          <button
            type="button"
            class="btn-press inline-flex items-center gap-1.5 min-h-[32px] px-2.5 py-1 rounded-lg text-[11.5px] font-bold bg-sky-500/20 text-sky-300 border border-sky-400/50 hover:bg-sky-500/30"
            @click="openAnalyzerModal('entity')"
          >
            <Icon icon="fa6-solid:user-shield" class="w-3.5 h-3.5 shrink-0" />
            <span>Scout Team / Player</span>
          </button>
        </div>
      </div>
    </div>

    <!-- Connected Folder-Style Tab Bar & Content -->
    <div class="mb-2">
      <nav class="workspace-tablist" role="tablist" aria-label="BetScout Workspace Sections">
        <button
          v-for="tab in workspaceTabs"
          :key="tab.id"
          type="button"
          role="tab"
          :aria-selected="activeTab === tab.id"
          :title="tab.label"
          class="workspace-tab whitespace-nowrap"
          :class="
            activeTab === tab.id
              ? 'workspace-tab-active flex-1 min-w-0'
              : 'workspace-tab-inactive shrink-0 lg:flex-1 px-3 lg:px-4'
          "
          @click="activeTab = tab.id"
        >
          <Icon :icon="tab.icon" class="w-4 h-4 shrink-0" :class="tab.iconColor" />
          <span
            class="truncate"
            :class="activeTab === tab.id ? 'inline' : 'hidden lg:inline'"
          >
            {{ tab.label }}
          </span>
          <span
            class="items-center whitespace-nowrap px-2 py-0.5 rounded-full text-[10px] font-bold tabular-nums border"
            :class="[
              tab.badgeClass,
              activeTab === tab.id ? 'hidden sm:inline-flex' : 'hidden xl:inline-flex',
            ]"
          >
            <template v-if="tab.id === 'ledger'">
              <span class="text-emerald-300">{{ settledWins }}W</span>
              <span class="text-slate-400 mx-0.5">–</span>
              <span class="text-rose-400">{{ settledLosses }}L</span>
              <span class="ml-1 text-amber-200">({{ profitU >= 0 ? '+' : '' }}{{ profitU.toFixed(1)}}{{ 'u)' }}</span>
            </template>
            <template v-else>{{ tab.badge }}</template>
          </span>
        </button>
      </nav>

      <div class="workspace-tabpanel" role="tabpanel">
        <!-- TAB 1: PICKS & LIVE IN-PLAY -->
        <div v-if="activeTab === 'picks'">
      <!-- Live In-Play Value Opportunities Radar Banner -->
      <div
        v-if="liveInPlayOpportunities.length > 0"
        class="card-surface rounded-2xl p-3.5 mb-3.5 border border-emerald-400/55 bg-gradient-to-r from-emerald-950/40 via-slate-900/90 to-sky-950/40"
      >
        <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
          <div class="inline-flex items-center gap-2 text-xs sm:text-sm font-extrabold text-emerald-300">
            <span class="live-blink-dot"></span>
            <Icon icon="fa6-solid:bolt" class="w-3.5 h-3.5 text-amber-300" />
            <span>Live In-Play Value Opportunities Radar ({{ liveInPlayOpportunities.length }} Active Signal{{ liveInPlayOpportunities.length !== 1 ? 's' : '' }})</span>
          </div>
          <span class="text-[11px] text-slate-300">
            Real-time Set-1 / SoT Dominance Rebound, Late-Goal Surge &amp; Active In-Play Bankers
          </span>
        </div>
        <div class="grid grid-cols-1 md:grid-cols-2 gap-2.5">
          <div
            v-for="op in liveInPlayOpportunities"
            :key="`inplay-op-${op.league}:${op.event_id}`"
            class="flex flex-wrap items-center justify-between gap-2 p-2.5 rounded-xl bg-slate-950/90 border border-emerald-400/40 text-xs"
          >
            <div class="space-y-0.5">
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="px-2 py-0.5 rounded text-[10px] font-extrabold bg-emerald-500/20 text-emerald-300 border border-emerald-400/50">
                  {{ op.signalBadge }}
                </span>
                <button
                  type="button"
                  class="font-extrabold text-white hover:text-sky-300"
                  @click="openMatchupModal(op.home, op.away, op.league)"
                >
                  {{ op.home }} vs {{ op.away }}
                </button>
              </div>
              <div class="text-[11px] text-slate-300">
                Pick: <b class="text-emerald-300">{{ op.pickLabel }}</b> · Live Score:
                <b class="text-white font-mono">{{ op.live_score || 'LIVE' }}</b> ·
                <span class="text-sky-300">{{ op.signalDetail }}</span>
              </div>
            </div>
            <div class="flex items-center gap-1.5">
              <button
                type="button"
                class="btn-press px-2.5 py-1 rounded-lg bg-sky-500/20 text-sky-300 border border-sky-400/50 text-[11px] font-bold"
                @click="openAnalyzerModal('entity', op.side === 'H' ? op.home : op.away)"
              >
                Scout Pick
              </button>
              <button
                type="button"
                class="btn-press px-2.5 py-1 rounded-lg bg-emerald-500/20 text-emerald-300 border border-emerald-400/50 text-[11px] font-bold"
                @click="openMatchupModal(op.home, op.away, op.league)"
              >
                Inspect Live &rarr;
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- Live In-Play Header -->
      <div class="flex flex-wrap justify-between items-center gap-2 mb-2">
        <h2 class="inline-flex items-center gap-2 text-sm font-bold text-rose-300 m-0">
          <span :class="store.liveBets.length > 0 ? 'live-blink-dot' : 'live-dot-idle'"></span>
          <span>Live In-Play Paper-Bets &amp; Tracked Events (Ongoing: {{ store.liveBets.length }})</span>
        </h2>
        <div v-if="store.isAdmin" class="flex flex-wrap items-center gap-1.5 w-full sm:w-auto">
          <input
            v-model="trackQuickInput"
            type="search"
            placeholder="+ Track any live/upcoming match (e.g. Shelton vs Kovacevic)..."
            class="flex-1 sm:min-w-[280px] bg-slate-900/90 text-white border border-slate-700 rounded-lg px-2.5 py-1 text-[11.5px]"
            @keydown.enter="onTrackLiveQuick"
          />
          <button
            type="button"
            class="btn-press inline-flex items-center gap-1.5 px-3 py-1 rounded-lg text-[11.5px] font-bold bg-sky-500/20 text-sky-300 border border-sky-400/50"
            @click="onTrackLiveQuick"
          >
            <Icon icon="fa6-solid:thumbtack" class="w-3.5 h-3.5" />
            <span>Track &amp; Analyze Live</span>
          </button>
        </div>
      </div>

      <!-- Mobile Live In-Play Cards (<768px) -->
      <div class="md:hidden space-y-2.5 mb-5">
        <div v-if="!store.liveBets.length" class="card-surface rounded-xl p-3.5 text-slate-300">
          No logged paper bets are currently in-play. Active matches move here automatically during kickoff!
        </div>
        <div
          v-for="tr in store.liveBets"
          :key="`mob-live-${tr.league}:${tr.event_id}`"
          class="card-surface rounded-xl p-3.5 border-l-2 border-l-rose-400"
        >
          <div class="flex justify-between items-center gap-2 mb-1.5">
            <span
              class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[10.5px] font-bold border"
              :class="getSportBadgeTheme(tr.sport_cat)"
            >
              <Icon
                v-if="getCompetitionFlagIconify(formatLeagueBadgeLabel(tr.league_label, tr.league, tr.home, tr.away), `${tr.league} ${tr.home} ${tr.away}`)"
                :icon="getCompetitionFlagIconify(formatLeagueBadgeLabel(tr.league_label, tr.league, tr.home, tr.away), `${tr.league} ${tr.home} ${tr.away}`)!"
                class="w-3.5 h-2.5 rounded-[2px] shrink-0"
              />
              <Icon v-else :icon="getSportIconify(tr.sport_cat)" class="w-3.5 h-3.5 shrink-0" />
              <span>{{ formatLeagueBadgeLabel(tr.league_label, tr.league, tr.home, tr.away) }}</span>
            </span>
            <span class="font-mono tabular-nums text-[11px] text-slate-300 inline-flex flex-wrap justify-end gap-x-1">
              <span class="whitespace-nowrap">{{ splitDateTimeParts(tr.kickoff_local || tr.kickoff).date }}</span>
              <span
                v-if="splitDateTimeParts(tr.kickoff_local || tr.kickoff).time"
                class="whitespace-nowrap"
              >{{ splitDateTimeParts(tr.kickoff_local || tr.kickoff).time }}</span>
            </span>
          </div>
          <button
            type="button"
            class="font-extrabold text-sm text-white hover:text-sky-300 text-left block mb-1.5"
            @click="openMatchupModal(tr.home, tr.away, tr.league)"
          >
            {{ tr.home }} <span class="text-slate-400 font-normal">vs</span> {{ tr.away }}
          </button>
          <div class="flex flex-wrap justify-between items-center gap-2">
            <div class="flex items-center gap-1.5">
              <b class="text-emerald-300">{{ tr.side === 'H' ? tr.home : tr.away }} ({{ tr.side }})</b>
              <span
                class="px-1.5 py-0.5 rounded text-[10px] font-bold border"
                :class="getTierBadgeClass(tr.tier)"
              >
                {{ tr.tier }}
              </span>
            </div>
            <div class="font-mono tabular-nums font-bold text-white">
              <span class="inline-block w-2 h-2 rounded-full bg-emerald-400 mr-1 animate-ping"></span>
              {{ tr.live_score || tr.score_str || '0-0 (LIVE)' }}
            </div>
          </div>
        </div>
      </div>

      <!-- Desktop Live In-Play Table (>=768px) -->
      <div class="hidden md:block table-surface rounded-2xl overflow-x-auto mb-5">
        <table class="w-full border-collapse text-xs">
          <thead>
            <tr class="bg-slate-900/90 text-slate-300 text-[11px] uppercase tracking-wider border-b border-slate-700/70 text-left">
              <th class="py-2.5 px-2.5 w-11 text-center">Sport</th>
              <th class="py-2.5 px-2.5">Competition</th>
              <th class="py-2.5 px-2.5">Kickoff</th>
              <th class="py-2.5 px-2.5">Matchup</th>
              <th class="py-2.5 px-2.5">Pick</th>
              <th class="py-2.5 px-2.5">Live Score</th>
              <th class="py-2.5 px-2.5">Odds / CLV</th>
              <th class="py-2.5 px-2.5">Live Status</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="!store.liveBets.length">
              <td colspan="8" class="py-3.5 px-3 text-slate-300">
                No logged paper bets are currently in-play. Active matches move here automatically during kickoff!
              </td>
            </tr>
            <tr
              v-for="tr in store.liveBets"
              :key="`${tr.league}:${tr.event_id}`"
              class="border-b border-slate-800/80 last:border-none hover:bg-slate-800/45"
            >
              <td class="py-2.5 px-2.5 text-center">
                <Icon
                  :icon="getSportIconify(tr.sport_cat)"
                  class="w-4 h-4 mx-auto"
                  :class="getSportIconColor(tr.sport_cat)"
                />
              </td>
              <td class="py-2.5 px-2.5">
                <span
                  class="inline-flex items-center gap-1.5 whitespace-nowrap px-2.5 py-0.5 rounded-md text-[10.5px] font-bold border"
                  :class="getSportBadgeTheme(tr.sport_cat || tr.league)"
                >
                  <Icon
                    v-if="getCompetitionFlagIconify(formatLeagueBadgeLabel(tr.league_label, tr.league, tr.home, tr.away), `${tr.league} ${tr.home} ${tr.away}`)"
                    :icon="getCompetitionFlagIconify(formatLeagueBadgeLabel(tr.league_label, tr.league, tr.home, tr.away), `${tr.league} ${tr.home} ${tr.away}`)!"
                    class="w-3.5 h-2.5 rounded-[2px] shrink-0"
                  />
                  <Icon v-else :icon="getSportIconify(tr.sport_cat || tr.league)" class="w-3.5 h-3.5 shrink-0" />
                  <span>{{ formatLeagueBadgeLabel(tr.league_label, tr.league, tr.home, tr.away) }}</span>
                </span>
              </td>
              <td class="py-2.5 px-2.5 font-mono tabular-nums text-slate-400">
                <span class="inline-flex flex-wrap gap-x-1">
                  <span class="whitespace-nowrap">{{ splitDateTimeParts(tr.kickoff_local || tr.kickoff).date }}</span>
                  <span
                    v-if="splitDateTimeParts(tr.kickoff_local || tr.kickoff).time"
                    class="whitespace-nowrap"
                  >{{ splitDateTimeParts(tr.kickoff_local || tr.kickoff).time }}</span>
                </span>
              </td>
              <td class="py-2.5 px-2.5">
                <div class="flex items-center gap-1.5">
                  <button
                    type="button"
                    class="font-bold text-white hover:text-sky-300 text-left transition-colors"
                    @click="openMatchupModal(tr.home, tr.away, tr.league)"
                  >
                    {{ tr.home }} <span class="text-slate-400 font-normal">vs</span> {{ tr.away }}
                  </button>
                  <button
                    type="button"
                    class="inline-flex items-center justify-center w-5 h-5 rounded bg-slate-900/90 border border-slate-700/80 text-sky-300 hover:border-sky-400 shrink-0"
                    :title="`Scout ${tr.side === 'H' ? tr.home : tr.away}`"
                    @click.stop="openAnalyzerModal('entity', tr.side === 'H' ? tr.home : tr.away)"
                  >
                    <Icon icon="fa6-solid:user-shield" class="w-2.5 h-2.5" />
                  </button>
                </div>
              </td>
              <td class="py-2.5 px-2.5">
                <div class="flex flex-wrap items-center gap-1.5">
                  <b class="text-emerald-300">{{ tr.side === 'H' ? tr.home : tr.away }} ({{ tr.side }})</b>
                  <span
                    class="pill-tip inline-flex items-center whitespace-nowrap px-1.5 py-0.5 rounded text-[10px] font-bold border cursor-help"
                    :class="getTierBadgeClass(tr.tier)"
                    :title="getBadgeTooltipText(tr.tier)"
                  >
                    {{ tr.tier }}
                  </span>
                </div>
              </td>
              <td class="py-2.5 px-2.5 font-mono tabular-nums font-bold text-white whitespace-nowrap">
                <span class="inline-block w-2 h-2 rounded-full bg-emerald-400 mr-1.5 animate-ping"></span>
                {{ tr.live_score || tr.score_str || '0-0 (LIVE)' }}
              </td>
              <td class="py-2.5 px-2.5 font-mono tabular-nums whitespace-nowrap">
                <b class="text-amber-300">{{ Number(tr.logged_best_odds || 1.3).toFixed(2) }}</b>
                <span class="text-slate-300 ml-1">
                  (Close {{ Number(tr.latest_close_odds || tr.logged_best_odds || 1.3).toFixed(2) }})
                </span>
              </td>
              <td class="py-2.5 px-2.5 whitespace-nowrap">
                <span
                  class="inline-flex items-center px-2 py-0.5 rounded text-[10.5px] font-bold border"
                  :class="
                    Number(tr.live_pnl || 0) > 0
                      ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50'
                      : Number(tr.live_pnl || 0) < 0
                        ? 'bg-rose-500/20 text-rose-300 border-rose-400/50'
                        : 'bg-amber-500/20 text-amber-300 border-amber-400/50'
                  "
                >
                  {{
                    Number(tr.live_pnl || 0) > 0
                      ? 'LIVE · LEADING'
                      : Number(tr.live_pnl || 0) < 0
                        ? 'LIVE · TRAILING'
                        : 'LIVE · LEVEL'
                  }}
                </span>
                <button
                  v-if="tr.tier === 'tracked_live' && store.isAdmin"
                  type="button"
                  class="btn-press ml-1.5 inline-flex items-center p-1 rounded border border-rose-500/50 text-rose-400"
                  @click="store.untrackLiveMatchup(tr.league, tr.event_id)"
                >
                  <Icon icon="fa6-solid:xmark" class="w-3 h-3" />
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- Best Bets Summary Header -->
      <div class="flex flex-wrap justify-between items-center gap-2 mb-2">
        <h2 class="text-sm font-bold text-sky-300 m-0">
          Best Bets Summary Table
        </h2>
        <div class="flex flex-wrap items-center gap-1.5">
          <button
            v-if="store.customSelectedMatches.size > 0"
            type="button"
            class="btn-press inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-bold bg-amber-500/20 text-amber-300 border border-amber-400/50"
            @click="store.clearCustomSelection()"
          >
            <Icon icon="fa6-solid:xmark" class="w-3 h-3" />
            <span>Clear ({{ store.customSelectedMatches.size }})</span>
          </button>
          <button
            type="button"
            class="btn-press inline-flex items-center gap-1.5 px-3 py-1 rounded-lg text-[11px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-400/50"
            title="Auto-select up to 3 uncorrelated 90+/100 Edge Score shields across distinct matches"
            @click="selectTop90EdgeCombo()"
          >
            <Icon icon="fa6-solid:bolt" class="w-3 h-3" />
            <span>Top 90+ Combo</span>
          </button>
          <button
            type="button"
            class="btn-press inline-flex items-center gap-1.5 px-3 py-1 rounded-lg text-[11px] font-bold bg-sky-500/20 text-sky-300 border border-sky-400/50"
            @click="activeTab = 'studio'"
          >
            <Icon icon="fa6-solid:calculator" class="w-3.5 h-3.5" />
            <span>Bet Slip &amp; Studio</span>
          </button>
        </div>
      </div>

      <!-- Responsive Mobile Best Bets Cards (<768px) -->
      <div class="md:hidden space-y-3 mb-5">
        <div v-if="!sortedBestBets.length" class="card-surface rounded-xl p-4 text-slate-300">
          No qualifying best bets match the current filter criteria.
        </div>
        <div
          v-for="b in sortedBestBets"
          :key="`mob-bet-${b.date}:${store.getBetSelectionKey(b)}`"
          class="card-surface rounded-xl p-3.5"
          :class="store.isCustomBetSelected(b) ? 'border-emerald-400/70' : ''"
        >
          <div class="flex justify-between items-center gap-2 mb-2">
            <label class="inline-flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                :checked="store.isCustomBetSelected(b)"
                class="accent-emerald-400 w-4 h-4"
                @change="store.toggleCustomMatch(b)"
              />
              <span
                class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[10.5px] font-bold border"
                :class="getSportBadgeTheme(b.sport_cat)"
              >
                <Icon
                  v-if="getCompetitionFlagIconify(b.competition, b.sport_league)"
                  :icon="getCompetitionFlagIconify(b.competition, b.sport_league)!"
                  class="w-3.5 h-2.5 rounded-[2px] shrink-0"
                />
                <Icon v-else :icon="getSportIconify(b.sport_cat)" class="w-3.5 h-3.5 shrink-0" />
                <span>{{ b.competition || b.sport_league }}</span>
              </span>
            </label>
            <span class="font-mono tabular-nums text-[11px] text-slate-300 inline-flex flex-wrap justify-end gap-x-1">
              <span class="whitespace-nowrap">{{ splitDateTimeParts(store.tzMode === 'utc' ? b.date : b.date_local).date }}</span>
              <span
                v-if="splitDateTimeParts(store.tzMode === 'utc' ? b.date : b.date_local).time"
                class="whitespace-nowrap"
              >{{ splitDateTimeParts(store.tzMode === 'utc' ? b.date : b.date_local).time }}</span>
            </span>
          </div>

          <button
            type="button"
            class="font-extrabold text-sm text-white hover:text-sky-300 text-left block mb-2"
            @click="openMatchupModal(b.home, b.away, b.sport_league)"
          >
            <template v-if="b.home && b.away && !String(b.match || '').includes('🔒')">
              {{ b.home }} <span class="text-slate-400 font-normal">vs</span> {{ b.away }}
            </template>
            <template v-else>{{ b.match }}</template>
          </button>

          <div class="flex flex-wrap items-center gap-1.5 mb-2.5">
            <b class="text-emerald-300 text-xs">{{ b.pick_name || b.pick }}</b>
            <span
              v-if="b.tier"
              class="px-1.5 py-0.5 rounded text-[10px] font-bold border"
              :class="getTierBadgeClass(b.tier)"
            >
              {{ b.tier }}
            </span>
            <span
              v-if="b.is_mispriced"
              class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-400/50"
            >
              <Icon icon="fa6-solid:wand-magic-sparkles" class="w-2.5 h-2.5" />
              <span>EDGE +{{ Number(b.edge_pp || 0).toFixed(1) }}pp</span>
            </span>
            <span
              v-if="b.xi_badge"
              class="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-bold border"
              :class="
                b.xi_status === 'CONFIRMED'
                  ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50'
                  : b.xi_status === 'SQUAD_TRACKED'
                    ? 'bg-sky-500/20 text-sky-300 border-sky-400/50'
                    : 'bg-slate-800/90 text-slate-300 border-slate-700'
              "
              :title="b.xi_tooltip || ''"
            >
              {{ b.xi_badge }}
            </span>
          </div>

          <div class="grid grid-cols-3 gap-2 pt-2 border-t border-slate-700/60 font-mono tabular-nums text-[11px]">
            <div>
              <span class="text-slate-400 block text-[10px]">WIN PROB</span>
              <b class="text-emerald-300">{{ (Number(b.win_prob || 0.5) * 100).toFixed(1) }}%</b>
            </div>
            <div>
              <span class="text-slate-400 block text-[10px]">FAIR ODDS</span>
              <b class="text-slate-200">{{ b.locked_pro ? '🔒' : Number(b.min_fair_odds || 1.35).toFixed(2) }}</b>
            </div>
            <div>
              <span class="text-slate-400 block text-[10px]">MARKET ODDS</span>
              <b class="text-amber-300">{{ b.locked_pro ? '🔒' : Number(b.odds || 1.3).toFixed(2) }}</b>
            </div>
          </div>
        </div>
      </div>

      <!-- Desktop Best Bets Table (>=768px) -->
      <div class="hidden md:block table-surface rounded-2xl overflow-x-auto mb-5">
        <table class="w-full border-collapse text-xs">
          <thead>
            <tr
              class="bg-slate-900/90 text-slate-300 text-[11px] uppercase tracking-wider border-b border-slate-700/70 text-left select-none"
            >
              <th class="py-2.5 px-2 w-9 text-center">Slip</th>
              <th class="py-2.5 px-2 w-11 text-center">Sport</th>
              <th class="py-2.5 px-2.5 cursor-pointer hover:text-white" @click="setBestBetsSort('comp')">
                Competition {{ sortInd('comp') }}
              </th>
              <th class="py-2.5 px-2.5 cursor-pointer hover:text-white" @click="setBestBetsSort('date')">
                Kickoff {{ sortInd('date') }}
              </th>
              <th class="py-2.5 px-2.5 cursor-pointer hover:text-white" @click="setBestBetsSort('match')">
                Matchup {{ sortInd('match') }}
              </th>
              <th class="py-2.5 px-2.5">Recommended Pick</th>
              <th class="py-2.5 px-2.5 cursor-pointer hover:text-white" @click="setBestBetsSort('win_prob')">
                Win Prob {{ sortInd('win_prob') }}
              </th>
              <th class="py-2.5 px-2.5 cursor-pointer hover:text-white" @click="setBestBetsSort('fair')">
                Fair Odds {{ sortInd('fair') }}
              </th>
              <th class="py-2.5 px-2.5">Score Projection</th>
              <th class="py-2.5 px-2.5 cursor-pointer hover:text-white" @click="setBestBetsSort('odds')">
                Odds / CLV &amp; Kelly {{ sortInd('odds') }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="!sortedBestBets.length">
              <td colspan="10" class="py-4 px-3 text-slate-300">
                No qualifying best bets match the current filter criteria.
              </td>
            </tr>
            <tr
              v-for="b in sortedBestBets"
              :key="`${b.date}:${store.getBetSelectionKey(b)}`"
              class="border-b border-slate-800/80 last:border-none hover:bg-slate-800/45 transition-colors"
              :class="store.isCustomBetSelected(b) ? 'bg-sky-500/15' : ''"
            >
              <td class="py-2.5 px-2 text-center">
                <input
                  type="checkbox"
                  :checked="store.isCustomBetSelected(b)"
                  class="accent-emerald-400 cursor-pointer w-3.5 h-3.5"
                  @change="store.toggleCustomMatch(b)"
                />
              </td>
              <td class="py-2.5 px-2 text-center">
                <Icon
                  :icon="getSportIconify(b.sport_cat)"
                  class="w-4 h-4 mx-auto"
                  :class="getSportIconColor(b.sport_cat)"
                />
              </td>
              <td class="py-2.5 px-2.5">
                <span
                  class="inline-flex items-center gap-1.5 whitespace-nowrap px-2.5 py-0.5 rounded-md text-[10.5px] font-bold border"
                  :class="getSportBadgeTheme(b.sport_cat)"
                >
                  <Icon
                    v-if="getCompetitionFlagIconify(b.competition, b.sport_league)"
                    :icon="getCompetitionFlagIconify(b.competition, b.sport_league)!"
                    class="w-3.5 h-2.5 rounded-[2px] shrink-0"
                  />
                  <Icon v-else :icon="getSportIconify(b.sport_cat)" class="w-3.5 h-3.5 shrink-0" />
                  <span>{{ b.competition || b.sport_league }}</span>
                </span>
              </td>
              <td class="py-2.5 px-2.5 font-mono tabular-nums text-slate-400">
                <span class="inline-flex flex-wrap gap-x-1">
                  <span class="whitespace-nowrap">{{ splitDateTimeParts(store.tzMode === 'utc' ? b.date : b.date_local).date }}</span>
                  <span
                    v-if="splitDateTimeParts(store.tzMode === 'utc' ? b.date : b.date_local).time"
                    class="whitespace-nowrap"
                  >{{ splitDateTimeParts(store.tzMode === 'utc' ? b.date : b.date_local).time }}</span>
                </span>
              </td>
              <td class="py-2.5 px-2.5">
                <div class="flex items-center gap-1.5">
                  <button
                    type="button"
                    class="font-bold text-white hover:text-sky-300 text-left transition-colors"
                    @click="openMatchupModal(b.home, b.away, b.sport_league)"
                  >
                    <template v-if="b.home && b.away && !String(b.match || '').includes('🔒')">
                      {{ b.home }} <span class="text-slate-400 font-normal">vs</span> {{ b.away }}
                    </template>
                    <template v-else>{{ b.match }}</template>
                  </button>
                  <button
                    v-if="!String(b.match || '').includes('🔒')"
                    type="button"
                    class="inline-flex items-center justify-center w-5 h-5 rounded bg-slate-900/90 border border-slate-700/80 text-sky-300 hover:border-sky-400 shrink-0"
                    :title="`Scout ${b.home || b.pick}`"
                    @click.stop="openAnalyzerModal('entity', b.home || b.pick)"
                  >
                    <Icon icon="fa6-solid:user-shield" class="w-2.5 h-2.5" />
                  </button>
                </div>
              </td>
              <td class="py-2.5 px-2.5">
                <div class="flex flex-wrap items-center gap-1.5">
                  <b class="text-emerald-300">{{ b.pick_name || b.pick }}</b>
                  <span
                    v-if="b.tier"
                    class="pill-tip inline-flex items-center whitespace-nowrap px-2 py-0.5 rounded-md text-[10px] font-bold border cursor-help"
                    :class="getTierBadgeClass(b.tier)"
                    :title="getBadgeTooltipText(b.tier)"
                  >
                    {{ b.tier }}
                  </span>
                  <span
                    v-if="b.is_mispriced"
                    class="pill-tip inline-flex items-center gap-1 whitespace-nowrap px-2 py-0.5 rounded-md text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-400/55 cursor-help shadow-[0_0_10px_rgba(16,185,129,0.2)]"
                    :title="`Bookmaker Odds Mispricing: +${Number(b.edge_pp || 0).toFixed(1)}pp probability edge (${b.mispricing_drivers || 'Model Edge'})`"
                  >
                    <Icon icon="fa6-solid:wand-magic-sparkles" class="w-2.5 h-2.5" />
                    <span>EDGE +{{ Number(b.edge_pp || 0).toFixed(1) }}pp</span>
                  </span>
                  <span
                    v-if="b.xi_badge"
                    class="pill-tip inline-flex items-center whitespace-nowrap px-2 py-0.5 rounded-md text-[10px] font-bold border cursor-help"
                    :class="
                      b.xi_status === 'CONFIRMED'
                        ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50'
                        : b.xi_status === 'SQUAD_TRACKED'
                          ? 'bg-sky-500/20 text-sky-300 border-sky-400/50'
                          : 'bg-slate-800/90 text-slate-300 border-slate-700'
                    "
                    :title="b.xi_tooltip || ''"
                  >
                    {{ b.xi_badge }}
                  </span>
                </div>
              </td>
              <td class="py-2.5 px-2.5 font-mono tabular-nums whitespace-nowrap">
                <div class="flex items-center gap-1.5">
                  <span class="font-bold text-emerald-300">{{ (Number(b.win_prob || 0.5) * 100).toFixed(1) }}%</span>
                  <span
                    v-if="b.edge_score"
                    class="px-1.5 py-0.2 rounded text-[10px] font-bold border"
                    :class="Number(b.edge_score) >= 85 ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50' : 'bg-sky-500/15 text-sky-300 border-sky-400/40'"
                    :title="`Quantitative Conviction Score: ${b.edge_score}/100 (blends Win Prob, EV%, Model Edge & Tier)`"
                  >
                    {{ b.edge_score }}/100
                  </span>
                </div>
                <div class="w-16 h-1.5 rounded-full bg-slate-800 overflow-hidden mt-1">
                  <div
                    class="h-full rounded-full"
                    :class="getWinProbBarColor(b.win_prob)"
                    :style="{ width: `${Math.min(100, Math.max(15, Number(b.win_prob || 0.5) * 100))}%` }"
                  ></div>
                </div>
              </td>
              <td class="py-2.5 px-2.5 font-mono tabular-nums text-slate-200 whitespace-nowrap">
                {{ b.locked_pro ? '🔒' : Number(b.min_fair_odds || 1.35).toFixed(2) }}
              </td>
              <td class="py-2.5 px-2.5">
                <div class="flex flex-wrap items-center gap-1.5">
                  <span class="text-sky-300">
                    <template
                      v-for="(seg, sIdx) in parseScorePredictionSegments(b.exact_score_pick)"
                      :key="sIdx"
                    >
                      <span v-if="seg.separatorBefore" class="text-slate-400 font-normal">{{ seg.separatorBefore }}</span>
                      <b v-if="seg.isOver60" class="font-extrabold text-white">{{ seg.text }}</b>
                      <span v-else class="font-normal">{{ seg.text }}</span>
                    </template>
                  </span>
                  <button
                    v-if="b.score_cluster_items?.length"
                    type="button"
                    class="btn-press inline-flex items-center gap-1 whitespace-nowrap px-2 py-0.5 rounded-md text-[10px] font-bold bg-fuchsia-500/20 text-fuchsia-300 border border-fuchsia-400/50 hover:bg-fuchsia-500/30"
                    @click="selectMatchForDutching(b.match)"
                  >
                    <Icon icon="fa6-solid:dice" class="w-3 h-3" />
                    <span>Split €</span>
                  </button>
                </div>
              </td>
              <td class="py-2.5 px-2.5 font-mono tabular-nums">
                <span v-if="b.locked_pro" class="text-slate-400">🔒</span>
                <div v-else class="flex flex-wrap items-center gap-1.5">
                  <b class="text-amber-300">{{ b.odds_display }}</b>
                  <span
                    class="whitespace-nowrap text-slate-300 cursor-help"
                    :title="CLV_TOOLTIP"
                  >
                    (CLV
                    <b :class="Number(b.clv_pct || 0) >= 0 ? 'text-emerald-300' : 'text-rose-400'">
                      {{ Number(b.clv_pct || 0) >= 0 ? '+' : '' }}{{ Number(b.clv_pct || 0).toFixed(1) }}%
                    </b>)
                  </span>
                  <span
                    class="whitespace-nowrap px-1.5 py-0.5 rounded bg-slate-900/90 border border-slate-700/80 text-[10px] font-bold text-emerald-300 cursor-help"
                    :title="`Recommended Stake (1u = €${store.unitStakeEur}) → Net Profit +€${(store.unitStakeEur * Math.max(0.05, Number(b.odds || 1.3) - 1)).toFixed(2)}`"
                  >
                    1u €{{ store.unitStakeEur }} &rarr; +€{{ Math.round(store.unitStakeEur * Math.max(0.05, Number(b.odds || 1.3) - 1)) }}
                  </span>
                  <span
                    v-if="Number(b.clv_pct || 0) >= 3.0"
                    class="pill-tip inline-flex items-center gap-1 whitespace-nowrap px-2 py-0.5 rounded-md text-[10px] font-bold bg-orange-500/20 text-orange-300 border border-orange-400/55 cursor-help"
                    :title="`Sharp Closing-Line Steam Move (+${Number(b.clv_pct || 0).toFixed(1)}% CLV)`"
                  >
                    <Icon icon="fa6-solid:fire" class="w-3 h-3" />
                    <span>STEAM +{{ Number(b.clv_pct || 0).toFixed(1) }}%</span>
                  </span>
                  <button
                    type="button"
                    class="btn-press inline-flex items-center p-1 rounded-md bg-slate-900 border border-slate-700 hover:border-sky-400 text-sky-300"
                    title="Share this pick + Notification Card to Discord / Telegram"
                    @click="openShareSinglePickModal(b)"
                  >
                    <Icon icon="fa6-solid:bullhorn" class="w-3 h-3" />
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- High-Probability Banker Profitability Booster Combos -->
      <section
        v-if="store.bankerBoosterCombos.length > 0"
        class="card-surface border border-emerald-400/50 rounded-2xl p-4 sm:p-5 mb-1"
      >
        <div class="flex flex-wrap justify-between items-center gap-2 mb-3.5">
          <div class="flex flex-wrap items-center gap-2">
            <Icon icon="fa6-solid:rocket" class="w-4 h-4 text-emerald-400" />
            <b class="text-sm text-emerald-300">High-Probability Banker Profitability Booster Combos</b>
            <span class="text-slate-300">
              Combines multiple high-win-probability (&ge;72%), lower-odds bankers into higher-yielding 2-Leg &amp;
              3-Leg multipliers
            </span>
          </div>
          <button
            type="button"
            class="btn-press inline-flex items-center gap-1.5 px-3 py-1 rounded-lg text-[11px] font-bold bg-slate-900 text-sky-300 border border-sky-400/50"
            @click="activeTab = 'studio'"
          >
            <Icon icon="fa6-solid:calculator" class="w-3.5 h-3.5" />
            <span>Customize Stake in Studio</span>
            <Icon icon="fa6-solid:arrow-right" class="w-3 h-3" />
          </button>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-3 gap-3.5">
          <div
            v-for="combo in store.bankerBoosterCombos"
            :key="combo.id"
            class="card-surface rounded-xl p-4 flex flex-col justify-between border-t-2 border-t-emerald-400"
          >
            <div>
              <div class="flex justify-between items-center gap-2 mb-1">
                <b class="text-white">{{ combo.title }}</b>
                <div class="flex items-center gap-1.5">
                  <span
                    class="inline-flex items-center whitespace-nowrap px-2 py-0.5 rounded-md text-[10px] font-bold font-mono tabular-nums bg-emerald-500/20 text-emerald-300 border border-emerald-400/50"
                  >
                    +{{ combo.netYieldPct }}% PROFIT BOOST
                  </span>
                  <button
                    type="button"
                    class="btn-press inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-slate-900 border border-emerald-400/50 hover:border-emerald-300 text-emerald-300 text-[10px] font-bold"
                    title="Send this combo to the Combo Saver Hedge & Cash-Out Calculator"
                    @click="sendComboToSaver(100, Number((100 * combo.combinedOdds).toFixed(2)), combo.legs[combo.legs.length - 1]?.odds || 1.35, (combo.legs[combo.legs.length - 1]?.win_prob || 0.72) * 100)"
                  >
                    <Icon icon="fa6-solid:scale-balanced" class="w-2.5 h-2.5" />
                    <span>Hedge Calc</span>
                  </button>
                  <button
                    type="button"
                    class="btn-press inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-slate-900 border border-sky-400/50 hover:border-sky-300 text-sky-300 text-[10px] font-bold"
                    title="Save to My Active Tickets"
                    @click="saveComboToMyTickets(combo.title, 100, combo.combinedOdds, combo.legs)"
                  >
                    <Icon icon="fa6-solid:bookmark" class="w-2.5 h-2.5" />
                    <span>Track</span>
                  </button>
                  <button
                    type="button"
                    class="btn-press inline-flex items-center p-1 rounded bg-slate-900 border border-slate-700 hover:border-sky-400 text-sky-300"
                    @click="openShareBoosterModal(combo)"
                  >
                    <Icon icon="fa6-solid:bullhorn" class="w-3 h-3" />
                  </button>
                </div>
              </div>
              <div class="text-slate-300 text-[11px] mb-2">{{ combo.description }}</div>
              <div class="divide-y divide-slate-800">
                <div
                  v-for="(leg, lIdx) in combo.legs"
                  :key="lIdx"
                  class="py-1 flex justify-between items-center text-[11.5px]"
                >
                  <span class="inline-flex items-center gap-1.5">
                    <span>{{ lIdx + 1 }}.</span>
                    <Icon
                      :icon="getSportIconify(leg.sport_cat)"
                      class="w-3.5 h-3.5 shrink-0"
                      :class="getSportIconColor(leg.sport_cat)"
                    />
                    <b class="text-white">{{ leg.pick_name || leg.pick }}</b>
                    <span class="text-slate-300">({{ leg.match }})</span>
                  </span>
                  <span class="font-mono tabular-nums whitespace-nowrap">
                    <b class="text-amber-300">{{ leg.odds.toFixed(2) }}</b>
                    <span class="text-emerald-300 ml-1">({{ (leg.win_prob * 100).toFixed(1) }}%)</span>
                  </span>
                </div>
              </div>
            </div>
            <div class="mt-2.5 pt-2 border-t border-slate-700/60 flex justify-between items-center text-xs font-mono tabular-nums">
              <span>
                Combined Odds: <b class="text-amber-300">{{ combo.combinedOdds.toFixed(2) }}x</b>
                (Fair {{ combo.fairOdds.toFixed(2) }})
              </span>
              <span>
                Hit Prob: <b class="text-emerald-300">{{ (combo.combinedProb * 100).toFixed(1) }}%</b> · €100 &rarr;
                <b class="text-emerald-300">€{{ (100 * combo.combinedOdds).toFixed(2) }}</b>
              </span>
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- TAB 2: BET SLIP, DUTCHING & COMBOS -->
    <div v-else-if="activeTab === 'studio'">
      <!-- Smart Bet Slip & Stake Allocation Optimizer -->
      <section class="card-surface rounded-2xl p-4 sm:p-5 mb-5">
        <div class="flex flex-wrap justify-between items-center gap-3 mb-3.5">
          <div class="flex flex-wrap items-center gap-2">
            <Icon icon="fa6-solid:calculator" class="w-4 h-4 text-sky-400" />
            <b class="text-sm text-sky-300">Smart Bet Slip &amp; Stake Allocation Optimizer</b>
            <span class="text-slate-300">
              Compare Combos vs. Kelly Singles vs. 65/35 Split
            </span>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              class="btn-press inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-emerald-500/20 text-emerald-300 border border-emerald-400/50 text-[11px] font-bold"
              title="Auto-select top 3 uncorrelated 90+/100 Edge Score shields across distinct matches"
              @click="selectTop90EdgeCombo()"
            >
              <Icon icon="fa6-solid:bolt" class="w-3 h-3" />
              <span>Top 90+ Combo</span>
            </button>
            <b>Stake (€):</b>
            <input
              v-model.number="betBudget"
              type="number"
              min="5"
              max="100000"
              step="5"
              class="w-24 bg-slate-950 text-emerald-300 border border-sky-400 rounded-lg px-2.5 py-1 text-xs font-extrabold font-mono tabular-nums"
            />
            <div class="flex gap-1">
              <button
                v-for="amt in [25, 50, 100, 250, 500]"
                :key="amt"
                type="button"
                class="btn-press px-2.5 py-1 rounded-full text-[11px] font-bold border tabular-nums"
                :class="
                  betBudget === amt
                    ? 'bg-sky-500/20 border-sky-400 text-sky-300'
                    : 'bg-slate-900 border-slate-700 text-slate-300'
                "
                @click="betBudget = amt"
              >
                €{{ amt }}
              </button>
            </div>
          </div>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-3 gap-3.5">
          <!-- Option A: Safe 2-Leg Combo -->
          <div class="card-surface border-t-2 border-t-emerald-400 rounded-xl p-4 flex flex-col justify-between">
            <div>
              <div class="flex justify-between items-center mb-1">
                <b>Option A · {{ slipComboLegs.length }}-Leg Combo</b>
                <span class="px-2 py-0.5 rounded text-[10px] font-bold font-mono tabular-nums bg-emerald-500/20 text-emerald-300 border border-emerald-400/50">
                  {{ (slipComboOdds || 1).toFixed(2) }}x
                </span>
              </div>
              <div class="text-slate-300 text-[11px] mb-2">
                Uncorrelated cross-league parlay
              </div>
              <div class="divide-y divide-slate-800">
                <div
                  v-for="(l, idx) in slipComboLegs"
                  :key="idx"
                  class="py-1 flex justify-between items-center text-[11.5px]"
                >
                  <span class="inline-flex items-center gap-1.5">
                    <span>{{ idx + 1 }}.</span>
                    <Icon
                      :icon="getSportIconify(l.sport_cat)"
                      class="w-3.5 h-3.5 shrink-0"
                      :class="getSportIconColor(l.sport_cat)"
                    />
                    <b>{{ l.pick_name || l.pick }}</b>
                    <span class="text-slate-300">({{ l.match }})</span>
                  </span>
                  <b class="font-mono tabular-nums text-amber-300">{{ l.odds.toFixed(2) }}</b>
                </div>
              </div>
            </div>
            <div class="mt-3 pt-2 border-t border-slate-700/60 flex justify-between text-xs font-mono tabular-nums">
              <span>
                Stake: <b>€{{ betBudget.toFixed(2) }}</b> ({{ (slipComboProb * 100).toFixed(1) }}% Hit)
              </span>
              <span class="text-emerald-300 font-bold">
                Return: €{{ (betBudget * slipComboOdds).toFixed(2) }} (+€{{
                  (betBudget * (slipComboOdds - 1)).toFixed(2)
                }})
              </span>
            </div>
          </div>

          <!-- Option B: Kelly Singles Portfolio -->
          <div class="card-surface border-t-2 border-t-sky-400 rounded-xl p-4 flex flex-col justify-between">
            <div>
              <div class="flex justify-between items-center mb-1">
                <b>Option B · {{ slipSinglesAlloc.length }} Kelly Singles</b>
                <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-sky-500/20 text-sky-300 border border-sky-400/50">
                  LOWEST VARIANCE
                </span>
              </div>
              <div class="text-slate-300 text-[11px] mb-2">
                Splits €{{ betBudget.toFixed(2) }} across {{ slipSinglesAlloc.length }} singles
              </div>
              <div class="divide-y divide-slate-800">
                <div
                  v-for="(s, idx) in slipSinglesAlloc"
                  :key="idx"
                  class="py-1 flex justify-between items-center text-[11.5px]"
                >
                  <span class="inline-flex items-center gap-1.5">
                    <Icon
                      :icon="getSportIconify(s.item.sport_cat)"
                      class="w-3.5 h-3.5 shrink-0"
                      :class="getSportIconColor(s.item.sport_cat)"
                    />
                    <b>{{ s.item.pick_name || s.item.pick }}</b>
                    <span class="text-slate-300">({{ s.item.odds.toFixed(2) }})</span>
                  </span>
                  <span class="font-mono tabular-nums">
                    Stake <b class="text-sky-300">€{{ s.stake.toFixed(2) }}</b> &rarr;
                    <b class="text-emerald-300">€{{ s.ret.toFixed(2) }}</b>
                  </span>
                </div>
              </div>
            </div>
            <div class="mt-3 pt-2 border-t border-slate-700/60 flex justify-between text-xs font-mono tabular-nums">
              <span>Total Budget: <b>€{{ betBudget.toFixed(2) }}</b></span>
              <span class="text-emerald-300 font-bold">
                All-Hit Return: €{{ slipSinglesTotalReturn.toFixed(2) }} (+€{{
                  (slipSinglesTotalReturn - betBudget).toFixed(2)
                }})
              </span>
            </div>
          </div>

          <!-- Option C: 65/35 Hybrid Split -->
          <div class="card-surface border-t-2 border-t-amber-400 rounded-xl p-4 flex flex-col justify-between">
            <div>
              <div class="flex justify-between items-center mb-1">
                <b>Option C · 65/35 Core Singles + Combo Booster</b>
                <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-amber-500/20 text-amber-300 border border-amber-400/50">
                  OPTIMAL SHARPE
                </span>
              </div>
              <div class="text-slate-300 text-[11px] mb-2">
                65% (€{{ (betBudget * 0.65).toFixed(2) }}) on Top 2 Singles protects your floor + 35% (€{{
                  (betBudget * 0.35).toFixed(2)
                }}) on 2-Leg Combo for upside
              </div>
              <div class="space-y-1 text-[11.5px]">
                <div class="flex justify-between py-1 border-b border-slate-800">
                  <span>Core Single #1: <b>{{ slipComboLegs[0]?.pick_name || '—' }}</b></span>
                  <span class="font-mono tabular-nums">
                    €{{ (betBudget * 0.325).toFixed(2) }} &rarr;
                    <b class="text-emerald-300">
                      €{{ (betBudget * 0.325 * (slipComboLegs[0]?.odds || 1)).toFixed(2) }}
                    </b>
                  </span>
                </div>
                <div class="flex justify-between py-1 border-b border-slate-800">
                  <span>Core Single #2: <b>{{ slipComboLegs[1]?.pick_name || '—' }}</b></span>
                  <span class="font-mono tabular-nums">
                    €{{ (betBudget * 0.325).toFixed(2) }} &rarr;
                    <b class="text-emerald-300">
                      €{{ (betBudget * 0.325 * (slipComboLegs[1]?.odds || 1)).toFixed(2) }}
                    </b>
                  </span>
                </div>
                <div class="flex justify-between py-1">
                  <span>2-Leg Combo Booster ({{ slipComboOdds.toFixed(2) }}x)</span>
                  <span class="font-mono tabular-nums">
                    €{{ (betBudget * 0.35).toFixed(2) }} &rarr;
                    <b class="text-emerald-300">€{{ (betBudget * 0.35 * slipComboOdds).toFixed(2) }}</b>
                  </span>
                </div>
              </div>
            </div>
            <div class="mt-3 pt-2 border-t border-slate-700/60 flex justify-between text-xs font-mono tabular-nums">
              <span>Floor Protection: <b>65% Core</b></span>
              <span class="text-emerald-300 font-bold">
                Full Sweep: €{{ slipHybridMaxReturn.toFixed(2) }} (+€{{ (slipHybridMaxReturn - betBudget).toFixed(2) }})
              </span>
            </div>
          </div>
        </div>
      </section>

      <!-- Exact-Score & Set-Score Dutching Splitter -->
      <section class="card-surface rounded-2xl p-4 sm:p-5 mb-5">
        <div class="flex flex-wrap justify-between items-center gap-3 mb-3.5">
          <div class="flex flex-wrap items-center gap-2">
            <Icon icon="fa6-solid:dice" class="w-4 h-4 text-fuchsia-400" />
            <b class="text-sm text-fuchsia-300">Exact-Score &amp; Set-Score Dutching Investment Splitter</b>
            <span class="text-slate-300">
              Pick any high-conviction match and enter your investment (€) — generates 2-Score &amp; 3-Score
              equal-payout splits
            </span>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <b>Match:</b>
            <select
              v-model="selectedDutchMatch"
              class="max-w-[300px] bg-slate-950 text-white border border-slate-700 rounded-lg px-2.5 py-1 text-xs font-semibold"
            >
              <option v-for="m in dutchEligibleMatches" :key="m.match" :value="m.match">
                {{ m.match }} ({{ m.pick_name || m.pick }})
              </option>
            </select>
            <b>Investment (€):</b>
            <input
              v-model.number="dutchStake"
              type="number"
              min="5"
              max="100000"
              step="5"
              class="w-20 bg-slate-950 text-emerald-300 border border-fuchsia-400 rounded-lg px-2.5 py-1 text-xs font-extrabold font-mono tabular-nums"
            />
          </div>
        </div>

        <div v-if="dutchSplit2 && dutchSplit3" class="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div class="card-surface border-t-2 border-t-sky-400 rounded-xl p-4">
            <div class="flex justify-between items-center mb-2">
              <b>Option 1 · 2-Score Equal-Payout Dutching Split</b>
              <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-sky-500/20 text-sky-300 border border-sky-400/50 font-mono tabular-nums">
                {{ dutchSplit2.effectiveOdds.toFixed(2) }}x Effective Odds
              </span>
            </div>
            <div class="divide-y divide-slate-800">
              <div
                v-for="(leg, idx) in dutchSplit2.legs"
                :key="idx"
                class="py-1.5 flex justify-between items-center text-xs font-mono tabular-nums"
              >
                <span>
                  Score #{{ idx + 1 }}: <b>{{ leg.label }}</b> ({{ leg.odds.toFixed(2) }})
                </span>
                <span>
                  Place <b class="text-emerald-300">€{{ leg.stake.toFixed(2) }}</b> &rarr; Payout
                  <b>€{{ leg.payout.toFixed(2) }}</b>
                </span>
              </div>
            </div>
            <div class="mt-2.5 pt-2 border-t border-slate-700/60 flex justify-between text-xs font-mono tabular-nums">
              <span>Total Stake: <b>€{{ dutchSplit2.totalStake.toFixed(2) }}</b></span>
              <span class="text-emerald-300 font-bold">
                Equal Payout: €{{ dutchSplit2.totalPayout.toFixed(2) }} (+€{{ dutchSplit2.netProfit.toFixed(2) }})
              </span>
            </div>
          </div>

          <div class="card-surface border-t-2 border-t-fuchsia-400 rounded-xl p-4">
            <div class="flex justify-between items-center mb-2">
              <b>Option 2 · 3-Score Cluster Dutching</b>
              <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-fuchsia-500/20 text-fuchsia-300 border border-fuchsia-400/50 font-mono tabular-nums">
                {{ dutchSplit3.effectiveOdds.toFixed(2) }}x Effective Odds
              </span>
            </div>
            <div class="divide-y divide-slate-800">
              <div
                v-for="(leg, idx) in dutchSplit3.legs"
                :key="idx"
                class="py-1.5 flex justify-between items-center text-xs font-mono tabular-nums"
              >
                <span>
                  Score #{{ idx + 1 }}: <b>{{ leg.label }}</b> ({{ leg.odds.toFixed(2) }})
                </span>
                <span>
                  Place <b class="text-emerald-300">€{{ leg.stake.toFixed(2) }}</b> &rarr; Payout
                  <b>€{{ leg.payout.toFixed(2) }}</b>
                </span>
              </div>
            </div>
            <div class="mt-2.5 pt-2 border-t border-slate-700/60 flex justify-between text-xs font-mono tabular-nums">
              <span>Total Stake: <b>€{{ dutchSplit3.totalStake.toFixed(2) }}</b></span>
              <span class="text-emerald-300 font-bold">
                Equal Payout: €{{ dutchSplit3.totalPayout.toFixed(2) }} (+€{{ dutchSplit3.netProfit.toFixed(2) }})
              </span>
            </div>
          </div>
        </div>
      </section>

      <!-- Combo Cash-Out vs. DIY Hedge Calculator ("Combo Saver" Widget) -->
      <section class="card-surface rounded-2xl p-4 sm:p-5 mb-5">
        <div class="flex flex-wrap justify-between items-center gap-3 mb-3.5">
          <div class="flex flex-wrap items-center gap-2">
            <Icon icon="fa6-solid:scale-balanced" class="w-4 h-4 text-emerald-400" />
            <b class="text-sm text-emerald-300">Combo Cash-Out vs. DIY Hedge Calculator ("Combo Saver")</b>
            <span class="text-slate-300">
              Won all legs except the final match? Compare the bookmaker's cash-out offer against a DIY opposing hedge or letting it ride
            </span>
          </div>
          <div class="flex flex-wrap items-center gap-2 text-xs">
            <label class="inline-flex items-center gap-1">
              <span class="text-slate-300 font-semibold">Original Stake (€):</span>
              <input
                v-model.number="comboSaverStake"
                type="number"
                min="1"
                step="10"
                class="w-18 bg-slate-950 text-white border border-slate-700 rounded-lg px-2 py-1 font-bold font-mono tabular-nums"
              />
            </label>
            <label class="inline-flex items-center gap-1">
              <span class="text-slate-300 font-semibold">Full Payout (€):</span>
              <input
                v-model.number="comboSaverPayout"
                type="number"
                min="2"
                step="10"
                class="w-20 bg-slate-950 text-emerald-300 border border-emerald-400/60 rounded-lg px-2 py-1 font-extrabold font-mono tabular-nums"
              />
            </label>
            <label class="inline-flex items-center gap-1">
              <span class="text-slate-300 font-semibold">Cash-Out Offer (€):</span>
              <input
                v-model.number="comboSaverCashout"
                type="number"
                min="0"
                step="5"
                class="w-20 bg-slate-950 text-amber-300 border border-amber-400/60 rounded-lg px-2 py-1 font-extrabold font-mono tabular-nums"
              />
            </label>
            <label class="inline-flex items-center gap-1">
              <span class="text-slate-300 font-semibold">Opposing Odds:</span>
              <input
                v-model.number="comboSaverOppOdds"
                type="number"
                min="1.05"
                step="0.05"
                class="w-18 bg-slate-950 text-sky-300 border border-sky-400/60 rounded-lg px-2 py-1 font-extrabold font-mono tabular-nums"
              />
            </label>
            <label class="inline-flex items-center gap-1">
              <span class="text-slate-300 font-semibold">Final Leg Win %:</span>
              <input
                v-model.number="comboSaverWinPct"
                type="number"
                min="5"
                max="98"
                step="1"
                class="w-16 bg-slate-950 text-violet-300 border border-violet-400/60 rounded-lg px-2 py-1 font-extrabold font-mono tabular-nums"
              />
            </label>
          </div>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-3 gap-3.5 text-xs">
          <!-- Card 1: Equal-Profit Full Hedge -->
          <div class="card-surface border-t-2 border-t-emerald-400 rounded-xl p-4 flex flex-col justify-between">
            <div>
              <div class="flex justify-between items-center mb-1.5">
                <b>1 · Equal-Profit DIY Hedge (Risk-Free Lock)</b>
                <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-400/50 font-mono tabular-nums">
                  {{ comboSaverCalc.hedgeBeatsCashout >= 0 ? `+€${comboSaverCalc.hedgeBeatsCashout.toFixed(2)} vs Cash-Out` : `€${comboSaverCalc.hedgeBeatsCashout.toFixed(2)}` }}
                </span>
              </div>
              <p class="text-slate-300 text-[11px] mb-2.5">
                Let your combo ticket ride and place a single opposing hedge bet at <b class="text-sky-300">@{{ comboSaverOppOdds.toFixed(2) }}</b> to lock identical profit regardless of who wins.
              </p>
              <div class="space-y-1 font-mono tabular-nums">
                <div class="flex justify-between py-1 border-b border-slate-800">
                  <span class="font-sans text-slate-300">Opposing Hedge Stake:</span>
                  <b class="text-sky-300">€{{ comboSaverCalc.equalHedgeStake.toFixed(2) }}</b>
                </div>
                <div class="flex justify-between py-1 border-b border-slate-800">
                  <span class="font-sans text-slate-300">Locked Pocket Cash:</span>
                  <b class="text-white">€{{ comboSaverCalc.equalPocketCash.toFixed(2) }}</b>
                </div>
                <div class="flex justify-between py-1">
                  <span class="font-sans text-slate-300">Guaranteed Net Profit:</span>
                  <b class="text-emerald-300">{{ formatEuroSigned(comboSaverCalc.equalNetProfit) }}</b>
                </div>
              </div>
            </div>
            <div class="mt-3 pt-2 border-t border-slate-700/60 flex justify-between font-mono tabular-nums text-[11px]">
              <span>Bookie Cash-Out Penalty: <b class="text-rose-300">{{ comboSaverCalc.cashoutPenaltyPct.toFixed(1) }}%</b></span>
              <b class="text-emerald-300">{{ comboSaverCalc.recommendedAction }}</b>
            </div>
          </div>

          <!-- Card 2: Freeroll / Principal Protection Hedge -->
          <div class="card-surface border-t-2 border-t-sky-400 rounded-xl p-4 flex flex-col justify-between">
            <div>
              <div class="flex justify-between items-center mb-1.5">
                <b>2 · Principal-Protection / +50% Lock Hedge</b>
                <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-sky-500/20 text-sky-300 border border-sky-400/50">
                  ASYMMETRIC UPSIDE
                </span>
              </div>
              <p class="text-slate-300 text-[11px] mb-2.5">
                Smaller opposing hedge that guarantees <b class="text-emerald-300">+€{{ comboSaverCalc.freerollMinProfit.toFixed(2) }}</b> minimum net profit if the final leg loses while keeping big upside if it wins.
              </p>
              <div class="space-y-1 font-mono tabular-nums">
                <div class="flex justify-between py-1 border-b border-slate-800">
                  <span class="font-sans text-slate-300">Partial Hedge Stake:</span>
                  <b class="text-sky-300">€{{ comboSaverCalc.freerollHedgeStake.toFixed(2) }}</b>
                </div>
                <div class="flex justify-between py-1 border-b border-slate-800">
                  <span class="font-sans text-slate-300">If Final Leg Loses (Net):</span>
                  <b class="text-amber-300">{{ formatEuroSigned(comboSaverCalc.freerollMinProfit) }}</b>
                </div>
                <div class="flex justify-between py-1">
                  <span class="font-sans text-slate-300">If Final Leg Wins (Net):</span>
                  <b class="text-emerald-300">{{ formatEuroSigned(comboSaverCalc.freerollMaxProfit) }}</b>
                </div>
              </div>
            </div>
            <div class="mt-3 pt-2 border-t border-slate-700/60 flex justify-between font-mono tabular-nums text-[11px]">
              <span>Total Outlay: <b>€{{ (comboSaverStake + comboSaverCalc.freerollHedgeStake).toFixed(2) }}</b></span>
              <span class="text-sky-300 font-bold">Zero Downside Risk</span>
            </div>
          </div>

          <!-- Card 3: Let It Ride vs. Bookmaker Cash-Out -->
          <div class="card-surface border-t-2 border-t-amber-400 rounded-xl p-4 flex flex-col justify-between">
            <div>
              <div class="flex justify-between items-center mb-1.5">
                <b>3 · Let It Ride EV vs. Cash-Out Offer</b>
                <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-amber-500/20 text-amber-300 border border-amber-400/50 font-mono tabular-nums">
                  Breakeven: {{ comboSaverCalc.breakevenWinPct.toFixed(1) }}%
                </span>
              </div>
              <p class="text-slate-300 text-[11px] mb-2.5">
                Declining €{{ comboSaverCashout.toFixed(2) }} to chase €{{ comboSaverPayout.toFixed(2) }} is equivalent to staking €{{ comboSaverCashout.toFixed(2) }} at <b class="text-amber-300">@{{ comboSaverCalc.impliedRideOdds.toFixed(2) }}</b>.
              </p>
              <div class="space-y-1 font-mono tabular-nums">
                <div class="flex justify-between py-1 border-b border-slate-800">
                  <span class="font-sans text-slate-300">Cash-Out Guaranteed Net:</span>
                  <b class="text-amber-300">{{ formatEuroSigned(comboSaverCashout - comboSaverStake) }}</b>
                </div>
                <div class="flex justify-between py-1 border-b border-slate-800">
                  <span class="font-sans text-slate-300">Expected Value of Riding:</span>
                  <b :class="comboSaverCalc.rideEvEur >= comboSaverCashout ? 'text-emerald-300' : 'text-rose-300'">
                    €{{ comboSaverCalc.rideEvEur.toFixed(2) }} ({{ formatEuroSigned(comboSaverCalc.rideEvEur - comboSaverCashout) }})
                  </b>
                </div>
                <div class="flex justify-between py-1">
                  <span class="font-sans text-slate-300">Unhedged Wipeout Risk:</span>
                  <b class="text-rose-300">{{ (100 - comboSaverWinPct).toFixed(1) }}% (-€{{ comboSaverStake.toFixed(2) }})</b>
                </div>
              </div>
            </div>
            <div class="mt-3 pt-2 border-t border-slate-700/60 flex justify-between font-mono tabular-nums text-[11px]">
              <span>Model Win Prob: <b>{{ comboSaverWinPct.toFixed(1) }}%</b></span>
              <b :class="comboSaverWinPct >= 72 ? 'text-emerald-300' : 'text-amber-300'">
                {{ comboSaverWinPct >= 72 ? 'High-Conviction Ride / Partial Hedge' : 'Hedge or Cash Out Recommended' }}
              </b>
            </div>
          </div>
        </div>
      </section>

      <!-- My Active Tickets ("My Bets" Personal Slip Tracker with Live Leg Grading & 1-Click Hedge) -->
      <section class="card-surface rounded-2xl p-4 sm:p-5 mb-5 border border-sky-400/40">
        <div class="flex flex-wrap justify-between items-center gap-2 mb-3">
          <div class="flex flex-wrap items-center gap-2">
            <Icon icon="fa6-solid:bookmark" class="w-4 h-4 text-sky-400" />
            <b class="text-sm text-sky-300">My Active Tickets ({{ store.myTickets.length }})</b>
            <span class="text-slate-300 text-xs">
              Live leg grading &amp; final-leg hedge calculator
            </span>
          </div>
          <button
            v-if="slipComboLegs.length >= 1"
            type="button"
            class="btn-press inline-flex items-center gap-1.5 px-3 py-1 rounded-lg bg-sky-500/20 text-sky-300 border border-sky-400/50 text-xs font-bold"
            @click="saveComboToMyTickets(`${slipComboLegs.length}-Leg Studio Ticket`, betBudget, slipComboOdds, slipComboLegs)"
          >
            <Icon icon="fa6-solid:plus" class="w-3 h-3" />
            <span>Save €{{ betBudget }} Slip ({{ slipComboOdds.toFixed(2) }}x)</span>
          </button>
        </div>

        <div v-if="!store.myTickets.length" class="text-xs text-slate-400 py-2">
          No saved tickets yet. Click <b>+ Track</b> on any pick or <b>Save Slip</b> above.
        </div>
        <div v-else class="grid grid-cols-1 md:grid-cols-2 gap-3.5 text-xs">
          <div
            v-for="tk in enrichedMyTickets"
            :key="tk.id"
            class="card-surface rounded-xl p-3.5 border-t-2"
            :class="tk.readyToHedge ? 'border-t-emerald-400 ring-1 ring-emerald-400/40' : 'border-t-sky-400'"
          >
            <div class="flex justify-between items-center gap-2 mb-2">
              <div class="flex items-center gap-1.5">
                <b class="text-white">{{ tk.title }}</b>
                <span
                  v-if="tk.readyToHedge"
                  class="px-2 py-0.5 rounded text-[10px] font-extrabold bg-emerald-500/20 text-emerald-300 border border-emerald-400/50"
                >
                  🔥 FINAL LEG HEDGE READY
                </span>
              </div>
              <div class="flex items-center gap-1.5 font-mono tabular-nums">
                <span>€{{ tk.stakeEur.toFixed(2) }} &rarr; <b class="text-emerald-300">€{{ tk.payoutEur.toFixed(2) }}</b></span>
                <button
                  type="button"
                  class="btn-press px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-400/50 text-[10px] font-sans font-bold"
                  @click="sendComboToSaver(tk.stakeEur, tk.payoutEur, tk.lastLegOdds, tk.lastLegWinPct)"
                >
                  Hedge Calc
                </button>
                <button
                  type="button"
                  class="btn-press p-1 rounded bg-slate-900 border border-slate-700 text-slate-400 hover:text-rose-300"
                  title="Remove ticket"
                  @click="store.removeMyTicket(tk.id)"
                >
                  <Icon icon="fa6-solid:trash" class="w-3 h-3" />
                </button>
              </div>
            </div>
            <div class="divide-y divide-slate-800/80">
              <div
                v-for="(lg, lIdx) in tk.gradedLegs"
                :key="lIdx"
                class="py-1 flex justify-between items-center text-[11px]"
              >
                <span class="truncate max-w-[260px]">
                  <b
                    class="mr-1 px-1.5 py-0.2 rounded text-[9.5px]"
                    :class="
                      lg.status === 'WON'
                        ? 'bg-emerald-500/20 text-emerald-300'
                        : lg.status === 'LOST'
                          ? 'bg-rose-500/20 text-rose-300'
                          : lg.status === 'LIVE'
                            ? 'bg-amber-500/20 text-amber-300'
                            : 'bg-slate-800 text-slate-300'
                    "
                  >{{ lg.status }}</b>
                  <span class="text-white font-semibold">{{ lg.pick }}</span>
                  <span class="text-slate-400 ml-1">({{ lg.match }})</span>
                </span>
                <span class="font-mono tabular-nums text-amber-300 shrink-0">
                  {{ lg.scoreStr ? `${lg.scoreStr} · ` : '' }}@{{ lg.odds.toFixed(2) }}
                </span>
              </div>
            </div>
            <div
              v-if="tk.readyToHedge || tk.liveCashoutEstEur > 0"
              class="mt-2.5 pt-2 border-t border-slate-800 flex flex-wrap justify-between items-center gap-2 text-[10.5px] font-mono tabular-nums"
            >
              <span class="text-slate-300">
                Est. Cash-Out: <b class="text-amber-300">~€{{ tk.liveCashoutEstEur.toFixed(2) }}</b>
                (Fair €{{ tk.fairCashoutEur.toFixed(2) }})
              </span>
              <span v-if="tk.readyToHedge" class="text-emerald-300 font-bold">
                DIY Hedge €{{ tk.diyHedgeStakeEur.toFixed(2) }} @{{ tk.oppOddsEst.toFixed(2) }} &rarr; Lock +€{{ tk.diyLockedNetProfitEur.toFixed(2) }} Net
              </span>
              <span v-else class="text-sky-300">
                {{ tk.wonCount }}/{{ tk.gradedLegs.length }} Won · {{ tk.liveCount }} In-Play
              </span>
            </div>
          </div>
        </div>
      </section>

      <!-- Recommended 2-Leg High-Probability Combos -->
      <section v-if="store.recommendedDoubles.length">
        <h2 class="inline-flex items-center gap-2 text-sm font-bold text-sky-300 mb-2.5">
          <Icon icon="fa6-solid:link" class="w-4 h-4" />
          <span>Recommended 2-Leg High-Probability Combos &amp; Parlays ({{ store.recommendedDoubles.length }} Variations)</span>
        </h2>
        <div class="grid grid-cols-1 md:grid-cols-2 gap-3.5 mb-6">
          <div
            v-for="(d, idx) in store.recommendedDoubles"
            :key="idx"
            class="card-surface rounded-xl p-4 border-t-2 border-t-cyan-400"
          >
            <div class="flex justify-between items-center mb-2">
              <div class="flex items-center gap-1.5">
                <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-400/50">
                  COMBO #{{ idx + 1 }}
                </span>
                <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-amber-500/20 text-amber-300 border border-amber-400/50">
                  {{ d.combo_label }}
                </span>
              </div>
              <div class="font-mono tabular-nums text-xs flex items-center gap-1.5">
                <span>
                  Odds: <b class="text-amber-300">{{ Number(d.combined_odds).toFixed(2) }}</b> · WinProb:
                  <b class="text-emerald-300">{{ (Number(d.combined_prob) * 100).toFixed(1) }}%</b>
                </span>
                <button
                  type="button"
                  class="btn-press inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-slate-900 border border-emerald-400/50 text-emerald-300 text-[10px] font-sans font-bold"
                  title="Send this 2-Leg Double to the Combo Saver Hedge Calculator"
                  @click="sendComboToSaver(betBudget, Number((betBudget * Number(d.combined_odds || 1)).toFixed(2)), Number(d.leg_2?.odds || 1.35), Number(d.leg_2?.win_prob || 0.72) * 100)"
                >
                  <Icon icon="fa6-solid:scale-balanced" class="w-2.5 h-2.5" />
                  <span>Hedge Calc</span>
                </button>
                <button
                  type="button"
                  class="btn-press inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-slate-900 border border-sky-400/50 text-sky-300 text-[10px] font-sans font-bold"
                  title="Save to My Active Tickets"
                  @click="saveComboToMyTickets(d.combo_label || `2-Leg Double #${idx + 1}`, betBudget, Number(d.combined_odds || 1), [d.leg_1, d.leg_2])"
                >
                  <Icon icon="fa6-solid:bookmark" class="w-2.5 h-2.5" />
                  <span>Track</span>
                </button>
              </div>
            </div>
            <div class="space-y-1 text-xs">
              <div class="inline-flex items-center gap-1.5 w-full">
                <span>1.</span>
                <Icon
                  :icon="getSportIconify(d.leg_1?.sport_cat || d.leg_1?.league)"
                  class="w-3.5 h-3.5 shrink-0"
                  :class="getSportIconColor(d.leg_1?.sport_cat || d.leg_1?.league)"
                />
                <b>{{ d.leg_1?.match }}</b> &rarr;
                <b class="text-emerald-300">{{ d.leg_1?.pick }}</b>
                <b class="font-mono tabular-nums text-amber-300">{{ Number(d.leg_1?.odds || 1).toFixed(2) }}</b>
              </div>
              <div class="inline-flex items-center gap-1.5 w-full">
                <span>2.</span>
                <Icon
                  :icon="getSportIconify(d.leg_2?.sport_cat || d.leg_2?.league)"
                  class="w-3.5 h-3.5 shrink-0"
                  :class="getSportIconColor(d.leg_2?.sport_cat || d.leg_2?.league)"
                />
                <b>{{ d.leg_2?.match }}</b> &rarr;
                <b class="text-emerald-300">{{ d.leg_2?.pick }}</b>
                <b class="font-mono tabular-nums text-amber-300">{{ Number(d.leg_2?.odds || 1).toFixed(2) }}</b>
              </div>
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- TAB 3: PAPER-BET LEDGER & ROI -->
    <div v-else-if="activeTab === 'ledger'">
      <h2 class="text-sm font-bold text-sky-300 mb-2">
        Settled Paper-Bets (Completed Results: <b class="text-white">{{ settledCount }}</b> · Wins:
        <b class="text-emerald-300">{{ settledWins }}W</b> · Losses:
        <b class="text-rose-400">{{ settledLosses }}L</b> · Realized Profit:
        <b class="text-emerald-300">{{ profitU >= 0 ? '+' : '' }}{{ profitU.toFixed(2) }}u ({{ formatEuroSigned(profitU * store.unitStakeEur) }})</b>)
      </h2>

      <div class="table-surface rounded-2xl overflow-x-auto mb-1">
        <table class="w-full border-collapse text-xs">
          <thead>
            <tr class="bg-slate-900/90 text-slate-300 text-[11px] uppercase tracking-wider border-b border-slate-700/70 text-left">
              <th class="py-2.5 px-2.5 w-11 text-center">Sport</th>
              <th class="py-2.5 px-2.5">League</th>
              <th class="py-2.5 px-2.5">Kickoff</th>
              <th class="py-2.5 px-2.5">Matchup</th>
              <th class="py-2.5 px-2.5">Pick</th>
              <th class="py-2.5 px-2.5">Final Score</th>
              <th class="py-2.5 px-2.5">Odds</th>
              <th class="py-2.5 px-2.5">Result / PNL</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="tr in store.settledBets"
              :key="`${tr.league}:${tr.event_id}`"
              class="border-b border-slate-800/80 last:border-none hover:bg-slate-800/45"
            >
              <td class="py-2.5 px-2.5 text-center">
                <Icon
                  :icon="getSportIconify(tr.sport_cat)"
                  class="w-4 h-4 mx-auto"
                  :class="getSportIconColor(tr.sport_cat)"
                />
              </td>
              <td class="py-2.5 px-2.5">
                <span
                  class="inline-flex items-center gap-1.5 whitespace-nowrap px-2.5 py-0.5 rounded-md text-[10.5px] font-bold border"
                  :class="getSportBadgeTheme(tr.sport_cat || tr.league)"
                >
                  <Icon
                    v-if="getCompetitionFlagIconify(formatLeagueBadgeLabel(tr.league_label, tr.league, tr.home, tr.away), `${tr.league} ${tr.home} ${tr.away}`)"
                    :icon="getCompetitionFlagIconify(formatLeagueBadgeLabel(tr.league_label, tr.league, tr.home, tr.away), `${tr.league} ${tr.home} ${tr.away}`)!"
                    class="w-3.5 h-2.5 rounded-[2px] shrink-0"
                  />
                  <Icon v-else :icon="getSportIconify(tr.sport_cat || tr.league)" class="w-3.5 h-3.5 shrink-0" />
                  <span>{{ formatLeagueBadgeLabel(tr.league_label, tr.league, tr.home, tr.away) }}</span>
                </span>
              </td>
              <td class="py-2.5 px-2.5 font-mono tabular-nums text-slate-400">
                <span class="inline-flex flex-wrap gap-x-1">
                  <span class="whitespace-nowrap">{{ splitDateTimeParts(tr.kickoff_local || tr.kickoff).date }}</span>
                  <span
                    v-if="splitDateTimeParts(tr.kickoff_local || tr.kickoff).time"
                    class="whitespace-nowrap"
                  >{{ splitDateTimeParts(tr.kickoff_local || tr.kickoff).time }}</span>
                </span>
              </td>
              <td class="py-2.5 px-2.5">
                <div class="flex items-center gap-1.5">
                  <button
                    type="button"
                    class="font-bold text-white hover:text-sky-300 text-left transition-colors cursor-pointer"
                    title="Click to inspect Match Details, H2H, Last-6 Form &amp; Score Matrix"
                    @click="openMatchupModal(tr.home, tr.away, tr.league)"
                  >
                    {{ tr.home }} <span class="text-slate-400 font-normal">vs</span> {{ tr.away }}
                  </button>
                  <button
                    type="button"
                    class="inline-flex items-center justify-center w-5 h-5 rounded bg-slate-900/90 border border-slate-700/80 text-sky-300 hover:border-sky-400 shrink-0"
                    :title="`Scout ${tr.side === 'H' ? tr.home : tr.away}`"
                    @click.stop="openAnalyzerModal('entity', tr.side === 'H' ? tr.home : tr.away)"
                  >
                    <Icon icon="fa6-solid:user-shield" class="w-2.5 h-2.5" />
                  </button>
                </div>
              </td>
              <td class="py-2.5 px-2.5">
                <b class="text-emerald-300">{{ tr.pick_display || `${tr.side === 'H' ? tr.home : tr.away} (${tr.side})` }}</b>
                <span
                  class="ml-1.5 px-1.5 py-0.5 rounded text-[10px] font-bold border"
                  :class="getTierBadgeClass(tr.tier)"
                >
                  {{ tr.tier }}
                </span>
              </td>
              <td class="py-2.5 px-2.5 font-mono tabular-nums">
                <b class="text-white font-bold">{{ splitScoreAndInterim(tr.score_str || tr.settled_score || '—').main }}</b>
                <span
                  v-if="splitScoreAndInterim(tr.score_str || tr.settled_score || '').interim"
                  class="text-slate-400 font-normal ml-1 text-[11px]"
                >{{ splitScoreAndInterim(tr.score_str || tr.settled_score || '').interim }}</span>
              </td>
              <td class="py-2.5 px-2.5 font-mono tabular-nums">
                <b class="text-amber-300">{{ Number(tr.logged_best_odds || 1.3).toFixed(2) }}</b>
              </td>
              <td class="py-2.5 px-2.5">
                <span
                  class="px-2 py-0.5 rounded text-[10.5px] font-bold border font-mono tabular-nums whitespace-nowrap"
                  :class="
                    Number(tr.pnl_best || 0) > 0
                      ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50'
                      : 'bg-rose-500/20 text-rose-300 border-rose-400/50'
                  "
                >
                  {{
                    Number(tr.pnl_best || 0) > 0
                      ? `WIN (+${Number(tr.pnl_best).toFixed(2)}u · ${formatEuroSigned(Number(tr.pnl_best) * store.unitStakeEur)})`
                      : `LOSS (${Number(tr.pnl_best).toFixed(2)}u · ${formatEuroSigned(Number(tr.pnl_best) * store.unitStakeEur)})`
                  }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- TAB 4: MODEL AUDIT & BACKTEST -->
    <div v-else-if="activeTab === 'audit'">
      <div class="grid grid-cols-1 md:grid-cols-2 gap-4 mb-1">
        <div class="card-surface rounded-2xl p-4 border-t-2 border-t-emerald-400">
          <b class="inline-flex items-center gap-1.5 text-sm text-emerald-300 mb-2">
            <Icon icon="fa6-solid:chart-line" class="w-4 h-4" />
            <span>By-Sport Settled Attribution</span>
          </b>
          <table class="w-full border-collapse text-xs">
            <thead>
              <tr class="text-left text-[11px] uppercase text-slate-300 border-b border-slate-700">
                <th class="py-2">Sport Group</th>
                <th class="py-2">Settled (W–L)</th>
                <th class="py-2">Win Rate</th>
                <th class="py-2">Profit (u)</th>
                <th class="py-2">ROI%</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="s in store.paperLedger?.by_sport || []"
                :key="s.sport"
                class="border-b border-slate-800 last:border-none"
              >
                <td class="py-2 font-bold text-white">{{ s.sport }}</td>
                <td class="py-2 font-mono tabular-nums">
                  {{ s.settled }} (<b class="text-emerald-300">{{ s.wins }}W</b> –
                  <b class="text-rose-400">{{ s.losses }}L</b>)
                </td>
                <td class="py-2 font-mono tabular-nums font-bold">{{ Number(s.win_rate_pct || 0).toFixed(1) }}%</td>
                <td
                  class="py-2 font-mono tabular-nums font-bold"
                  :class="Number(s.profit_u || 0) >= 0 ? 'text-emerald-300' : 'text-rose-400'"
                >
                  {{ Number(s.profit_u || 0) >= 0 ? '+' : '' }}{{ Number(s.profit_u || 0).toFixed(2) }}u
                </td>
                <td
                  class="py-2 font-mono tabular-nums font-bold"
                  :class="Number(s.roi_pct || 0) >= 0 ? 'text-cyan-300' : 'text-rose-400'"
                >
                  {{ Number(s.roi_pct || 0) >= 0 ? '+' : '' }}{{ Number(s.roi_pct || 0).toFixed(1) }}%
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="card-surface rounded-2xl p-4 border-t-2 border-t-violet-400">
          <b class="inline-flex items-center gap-1.5 text-sm text-violet-300 mb-2">
            <Icon icon="fa6-solid:microscope" class="w-4 h-4" />
            <span>Calibration &amp; Tier Attribution</span>
          </b>
          <table class="w-full border-collapse text-xs">
            <thead>
              <tr class="text-left text-[11px] uppercase text-slate-300 border-b border-slate-700">
                <th class="py-2">Tier</th>
                <th class="py-2">Settled (W–L)</th>
                <th class="py-2">Exp Win%</th>
                <th class="py-2">Realized Win%</th>
                <th class="py-2">ROI%</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="t in store.paperLedger?.by_tier || []"
                :key="t.tier"
                class="border-b border-slate-800 last:border-none"
              >
                <td class="py-2">
                  <span class="px-2 py-0.5 rounded text-[10px] font-bold border" :class="getTierBadgeClass(t.tier)">
                    {{ t.tier }}
                  </span>
                </td>
                <td class="py-2 font-mono tabular-nums">
                  {{ t.settled }} (<b class="text-emerald-300">{{ t.wins }}W</b> –
                  <b class="text-rose-400">{{ t.losses }}L</b>)
                </td>
                <td class="py-2 font-mono tabular-nums">{{ Number(t.expected_win_pct || 0).toFixed(1) }}%</td>
                <td class="py-2 font-mono tabular-nums font-bold text-emerald-300">
                  {{ Number(t.realized_win_pct || 0).toFixed(1) }}%
                </td>
                <td
                  class="py-2 font-mono tabular-nums font-bold"
                  :class="Number(t.roi_pct || 0) >= 0 ? 'text-cyan-300' : 'text-rose-400'"
                >
                  {{ Number(t.roi_pct || 0) >= 0 ? '+' : '' }}{{ Number(t.roi_pct || 0).toFixed(1) }}%
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- By-Market Settled Attribution Table -->
      <div
        v-if="store.paperLedger?.by_market?.length"
        class="card-surface rounded-2xl p-4 border-t-2 border-t-fuchsia-400 mt-4 mb-1"
      >
        <b class="inline-flex items-center gap-1.5 text-sm text-fuchsia-300 mb-2">
          <Icon icon="fa6-solid:layer-group" class="w-4 h-4" />
          <span>By-Market Attribution (ML / 1X2 vs. Double Chance &amp; Handicaps vs. Totals)</span>
        </b>
        <table class="w-full border-collapse text-xs">
          <thead>
            <tr class="text-left text-[11px] uppercase text-slate-300 border-b border-slate-700">
              <th class="py-2">Market Archetype</th>
              <th class="py-2">Settled (W–L)</th>
              <th class="py-2">Win Rate</th>
              <th class="py-2">Profit (u)</th>
              <th class="py-2">ROI%</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="m in store.paperLedger.by_market"
              :key="m.market"
              class="border-b border-slate-800 last:border-none"
            >
              <td class="py-2 font-bold text-white">{{ m.market }}</td>
              <td class="py-2 font-mono tabular-nums">
                {{ m.settled }} (<b class="text-emerald-300">{{ m.wins }}W</b> –
                <b class="text-rose-400">{{ m.losses }}L</b>)
              </td>
              <td class="py-2 font-mono tabular-nums font-bold">{{ Number(m.win_rate_pct || 0).toFixed(1) }}%</td>
              <td
                class="py-2 font-mono tabular-nums font-bold"
                :class="Number(m.profit_u || 0) >= 0 ? 'text-emerald-300' : 'text-rose-400'"
              >
                {{ Number(m.profit_u || 0) >= 0 ? '+' : '' }}{{ Number(m.profit_u || 0).toFixed(2) }}u
              </td>
              <td
                class="py-2 font-mono tabular-nums font-bold"
                :class="Number(m.roi_pct || 0) >= 0 ? 'text-cyan-300' : 'text-rose-400'"
              >
                {{ Number(m.roi_pct || 0) >= 0 ? '+' : '' }}{{ Number(m.roi_pct || 0).toFixed(1) }}%
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
      </div>
    </div>

    <!-- TAB 5: MODEL INTELLIGENCE (admin) -->
    <ModelIntelligence v-if="activeTab === 'intel' && store.isAdmin" />

    <!-- App Footer -->
    <footer class="border-t border-slate-700/45 pt-4 mt-4 text-[11.5px] text-slate-400 flex flex-wrap justify-between items-center gap-3">
      <div class="flex items-center gap-2">
        <img src="/betscout-logo.svg?v=7.3" width="18" height="18" alt="BetScout" class="rounded" />
        <span>
          &copy; {{ currentYear }} <strong class="text-slate-200">BetScout</strong> · Quantitative Sports Edge &amp;
          Score Intelligence. All rights reserved.
        </span>
      </div>
      <div class="font-mono text-[11px] text-slate-400/95 bg-slate-900/65 border border-slate-700/50 px-2.5 py-0.5 rounded-full">
        v{{ appVersion }} ({{ commitHash }})
      </div>
      <div class="flex flex-wrap gap-4">
        <router-link to="/" class="hover:text-white">Home &amp; Membership Plans</router-link>
        <router-link to="/docs" class="hover:text-white text-sky-300 font-semibold">User Guide</router-link>
        <a href="/api/docs" target="_blank" class="hover:text-white">API Documentation</a>
      </div>
    </footer>

    <!-- FLOATING CUSTOM SLIP DOCK (Appears when >=1 matches checked) -->
    <div
      v-if="store.customSelectedMatches.size > 0"
      class="fixed bottom-4 left-1/2 -translate-x-1/2 z-40 flex flex-wrap items-center gap-4 bg-slate-950/95 border border-emerald-400/70 rounded-2xl px-5 py-3 shadow-2xl backdrop-blur-xl"
    >
      <div class="flex items-center gap-2">
        <span
          class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-extrabold bg-emerald-500/20 text-emerald-300 tabular-nums"
        >
          <Icon icon="fa6-solid:square-check" class="w-3.5 h-3.5" />
          <span>{{ store.customSelectedMatches.size }} Selected</span>
        </span>
        <span class="text-xs text-slate-200 font-mono tabular-nums">
          Combined Odds: <b class="text-amber-300">{{ customSlipCombinedOdds.toFixed(2) }}x</b>
        </span>
      </div>
      <div class="flex items-center gap-2">
        <button
          type="button"
          class="btn-press inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-extrabold bg-gradient-to-r from-emerald-400 to-teal-300 text-slate-950"
          @click="activeTab = 'studio'"
        >
          <Icon icon="fa6-solid:calculator" class="w-3.5 h-3.5" />
          <span>Optimize in Bet Slip Studio</span>
          <Icon icon="fa6-solid:arrow-right" class="w-3.5 h-3.5" />
        </button>
        <button
          type="button"
          class="btn-press inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl text-xs font-semibold bg-slate-900 text-slate-200 border border-slate-700"
          @click="store.clearCustomSelection()"
        >
          <Icon icon="fa6-solid:xmark" class="w-3.5 h-3.5" />
          <span>Clear</span>
        </button>
      </div>
    </div>

    <!-- MODAL 1: MATCHUP DRILL-DOWN INSPECTOR -->
    <div
      v-if="inspectorModalOpen"
      class="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"
      @click.self="inspectorModalOpen = false"
    >
      <div class="card-surface rounded-2xl max-w-[680px] w-full max-h-[78vh] flex flex-col p-5">
        <div class="flex justify-between items-center gap-2 mb-3 pb-2.5 border-b border-slate-700 shrink-0">
          <b class="inline-flex items-center gap-1.5 text-sm text-sky-300">
            <Icon icon="fa6-solid:magnifying-glass" class="w-4 h-4 shrink-0" />
            <span class=" whitespace-nowrap">{{ inspectorTitle }}</span>
          </b>
          <div class="flex items-center gap-2 shrink-0">
            <router-link
              v-if="inspectorData && !inspectorLockedPro"
              :to="
                inspectorData.sr_match_id
                  ? `/match/${inspectorData.sr_match_id}`
                  : `/match/lookup?home=${encodeURIComponent(inspectorData.home || '')}&away=${encodeURIComponent(inspectorData.away || '')}&league=${encodeURIComponent(inspectorData.league || '')}`
              "
              class="btn-press h-8 px-3 rounded-lg bg-sky-500/20 text-sky-300 border border-sky-400/50 text-xs font-semibold leading-none inline-flex items-center justify-center gap-1.5 no-underline whitespace-nowrap"
              @click="inspectorModalOpen = false"
            >
              <span>Full Match Center</span>
              <Icon icon="fa6-solid:arrow-right" class="w-3.5 h-3.5 shrink-0" />
            </router-link>
            <button
              type="button"
              class="btn-press h-8 px-3 rounded-lg bg-slate-900 text-slate-200 border border-slate-700 text-xs font-semibold leading-none inline-flex items-center justify-center gap-1.5 whitespace-nowrap"
              @click="inspectorModalOpen = false"
            >
              <span>Close</span>
              <Icon icon="fa6-solid:xmark" class="w-3.5 h-3.5 shrink-0" />
            </button>
          </div>
        </div>
        <div class="relative flex-1 min-h-0 flex">
          <div
            ref="inspectorScrollRef"
            class="custom-scrollbar flex-1 min-h-0"
            :class="inspectorScrollShow ? 'pr-2.5' : ''"
            @scroll="updateInspectorScrollbar"
          >
        <div v-if="inspectorLoading" class="py-8 px-4 flex flex-col items-center justify-center gap-3 text-slate-300">
          <div class="inline-flex items-center gap-2 text-xs font-semibold text-sky-300">
            <Icon icon="fa6-solid:arrows-rotate" class="w-3.5 h-3.5 animate-spin text-sky-400" />
            <span>Loading H2H, Last-6 Form &amp; Score Matrix...</span>
          </div>
          <div
            role="progressbar"
            aria-label="Loading match details"
            class="w-full max-w-[300px] h-1.5 rounded-full bg-slate-900/95 border border-slate-700/80 overflow-hidden"
          >
            <div class="modal-loading-bar"></div>
          </div>
        </div>
        <div v-else-if="inspectorLockedPro" class="p-4 bg-slate-900 border border-sky-400/40 rounded-xl text-center">
          <div class="inline-flex items-center gap-1.5 text-base font-extrabold text-white mb-1.5">
            <Icon icon="fa6-solid:lock" class="w-4 h-4 text-amber-400" />
            <span>BetScout Pro Subscriber Pick</span>
          </div>
          <div class="text-slate-300 mb-4">
            Full matchup names, H2H history, Dixon-Coles exact-score matrices &amp; 2-leg combos are reserved for
            active <b>BetScout Pro</b> members.
          </div>
          <div class="flex justify-center gap-3">
            <button
              type="button"
              class="btn-press inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-sky-500/20 text-sky-300 border border-sky-400/50 font-bold"
              @click="
                inspectorModalOpen = false;
                store.triggerSignInOut();
              "
            >
              <Icon icon="fa6-solid:lock" class="w-3.5 h-3.5" />
              <span>Sign In with Google</span>
            </button>
            <router-link
              to="/#pricing"
              class="btn-press inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-emerald-500/20 text-emerald-300 border border-emerald-400/50 font-bold no-underline"
              @click="inspectorModalOpen = false"
            >
              <Icon icon="fa6-solid:rocket" class="w-3.5 h-3.5" />
              <span>View Membership Plans</span>
              <Icon icon="fa6-solid:arrow-right" class="w-3.5 h-3.5" />
            </router-link>
          </div>
        </div>
        <div v-else-if="inspectorData" class="space-y-4">
          <div
            v-if="inspectorData.pick_detail && Object.keys(inspectorData.pick_detail).length"
            class="p-3.5 rounded-xl bg-slate-900/90 border border-slate-700/80 flex flex-wrap justify-between items-center gap-3 text-xs"
          >
            <div>
              <span class="text-slate-400 block text-[10px] uppercase tracking-wider font-bold">Model Selection</span>
              <b class="text-emerald-300 text-sm">
                {{ inspectorData.pick_detail.pick || (inspectorData.pick_detail.side === 'H' ? inspectorData.home : inspectorData.away) }}
              </b>
              <span
                v-if="inspectorData.pick_detail.tier"
                class="ml-1.5 px-1.5 py-0.5 rounded text-[10px] font-bold border"
                :class="getTierBadgeClass(inspectorData.pick_detail.tier)"
              >
                {{ inspectorData.pick_detail.tier }}
              </span>
            </div>
            <div class="font-mono tabular-nums">
              <span class="text-slate-400 block text-[10px] uppercase tracking-wider font-bold">Odds</span>
              <b class="text-amber-300 text-sm">{{ Number(inspectorData.pick_detail.best_odds || inspectorData.pick_detail.odds || 1.3).toFixed(2) }}</b>
            </div>
            <div v-if="inspectorData.pick_detail.settled_score" class="font-mono tabular-nums">
              <span class="text-slate-400 block text-[10px] uppercase tracking-wider font-bold">Final Score</span>
              <span class="text-sm">
                <b class="text-white font-bold">{{ splitScoreAndInterim(inspectorData.pick_detail.settled_score).main }}</b>
                <span
                  v-if="splitScoreAndInterim(inspectorData.pick_detail.settled_score).interim"
                  class="text-slate-400 font-normal ml-1 text-xs"
                >{{ splitScoreAndInterim(inspectorData.pick_detail.settled_score).interim }}</span>
              </span>
            </div>
            <div v-if="inspectorData.pick_detail.pnl_best !== undefined && inspectorData.pick_detail.pnl_best !== null">
              <span
                class="px-2.5 py-1 rounded-md text-xs font-bold border font-mono tabular-nums"
                :class="
                  Number(inspectorData.pick_detail.pnl_best) > 0
                    ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50'
                    : 'bg-rose-500/20 text-rose-300 border-rose-400/50'
                "
              >
                {{
                  Number(inspectorData.pick_detail.pnl_best) > 0
                    ? `WIN (+${Number(inspectorData.pick_detail.pnl_best).toFixed(2)}u)`
                    : `LOSS (${Number(inspectorData.pick_detail.pnl_best).toFixed(2)}u)`
                }}
              </span>
            </div>
          </div>

          <!-- High-Conviction Secondary Market Opportunities (Over/Under, Double Chance, DNB, +1.5 Sets, 2:0 Sets) -->
          <div
            v-if="inspectorData.pick_detail?.secondary_opportunities?.length"
            class="p-3 rounded-xl bg-slate-900/80 border border-emerald-400/35 space-y-2 text-xs"
          >
            <div class="text-[11px] font-extrabold uppercase tracking-wider text-emerald-300">
              High-Conviction Secondary Market Opportunities
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <div
                v-for="(sec, sIdx) in inspectorData.pick_detail.secondary_opportunities"
                :key="sIdx"
                class="p-2.5 rounded-lg bg-slate-950/90 border border-slate-700/80 flex flex-col justify-between gap-1"
              >
                <div class="flex justify-between items-center gap-2">
                  <b class="text-white">{{ sec.pick_name }}</b>
                  <span
                    class="px-1.5 py-0.5 rounded text-[10px] font-bold border shrink-0"
                    :class="getTierBadgeClass(sec.tier)"
                  >
                    {{ sec.tier }}
                  </span>
                </div>
                <div class="font-mono tabular-nums text-[11px] text-slate-300 flex flex-wrap gap-2">
                  <span>Odds: <b class="text-amber-300">{{ Number(sec.odds).toFixed(2) }}</b></span>
                  <span>WinProb: <b class="text-emerald-300">{{ (Number(sec.win_prob) * 100).toFixed(1) }}%</b></span>
                  <span>Fair: <b class="text-sky-300">{{ Number(sec.min_fair_odds).toFixed(2) }}</b></span>
                  <span v-if="sec.ev_pct !== undefined">EV: <b class="text-emerald-300">+{{ Number(sec.ev_pct).toFixed(1) }}%</b></span>
                </div>
                <div v-if="sec.rationale" class="text-[10.5px] text-slate-400">{{ sec.rationale }}</div>
              </div>
            </div>
          </div>

          <!-- Seamless 2-Way / 3-Way Win Probability Bar -->
          <div
            v-if="inspectorData.win_prob_bar"
            class="p-3 rounded-xl bg-slate-900/75 border border-slate-800"
          >
            <div class="flex justify-between items-center text-[11.5px] font-bold font-mono tabular-nums mb-1.5">
              <span class="text-sky-300">
                {{ inspectorData.home }} — {{ inspectorData.win_prob_bar.home_pct }}%<span v-if="inspectorData.win_prob_bar.odds_home" class="text-slate-400 font-normal ml-1">({{ Number(inspectorData.win_prob_bar.odds_home).toFixed(2) }})</span>
              </span>
              <span v-if="Number(inspectorData.win_prob_bar.draw_pct || 0) > 0.5" class="text-slate-300">
                Draw — {{ inspectorData.win_prob_bar.draw_pct }}%<span v-if="inspectorData.win_prob_bar.odds_draw" class="text-slate-400 font-normal ml-1">({{ Number(inspectorData.win_prob_bar.odds_draw).toFixed(2) }})</span>
              </span>
              <span class="text-amber-300">
                {{ inspectorData.away }} — {{ inspectorData.win_prob_bar.away_pct }}%<span v-if="inspectorData.win_prob_bar.odds_away" class="text-slate-400 font-normal ml-1">({{ Number(inspectorData.win_prob_bar.odds_away).toFixed(2) }})</span>
              </span>
            </div>
            <div class="h-2.5 rounded-full bg-slate-950 overflow-hidden flex gap-0">
              <div
                class="h-full bg-gradient-to-r from-sky-500 to-cyan-400"
                :style="{ width: `${inspectorData.win_prob_bar.home_pct}%` }"
              ></div>
              <div
                v-if="Number(inspectorData.win_prob_bar.draw_pct || 0) > 0.5"
                class="h-full bg-gradient-to-r from-slate-500 to-slate-400"
                :style="{ width: `${inspectorData.win_prob_bar.draw_pct}%` }"
              ></div>
              <div
                class="h-full bg-gradient-to-r from-amber-500 to-rose-500"
                :style="{ width: `${inspectorData.win_prob_bar.away_pct}%` }"
              ></div>
            </div>
          </div>

          <!-- Surface Splits or Missing/Injured Players Telemetry -->
          <div
            v-if="
              inspectorData.live_intel?.tennis_surface_records?.home ||
              inspectorData.live_intel?.home_injuries?.length ||
              inspectorData.live_intel?.away_injuries?.length
            "
            class="p-3 rounded-xl bg-slate-900/75 border border-slate-800 space-y-1.5 text-[11.5px]"
          >
            <div
              v-if="inspectorData.live_intel?.tennis_surface_records?.home || inspectorData.live_intel?.tennis_surface_records?.away"
              class="flex flex-wrap justify-between gap-2 font-mono tabular-nums"
            >
              <span v-if="inspectorData.live_intel.tennis_surface_records.home" class="text-slate-300">
                <b class="text-sky-300">{{ inspectorData.home }}:</b>
                Season <b class="text-white">{{ inspectorData.live_intel.tennis_surface_records.home.season_wl }}</b>
                (Hard {{ inspectorData.live_intel.tennis_surface_records.home.hard_wl }} · Indoor {{ inspectorData.live_intel.tennis_surface_records.home.indoor_wl }} · Clay {{ inspectorData.live_intel.tennis_surface_records.home.clay_wl }})
              </span>
              <span v-if="inspectorData.live_intel.tennis_surface_records.away" class="text-slate-300">
                <b class="text-amber-300">{{ inspectorData.away }}:</b>
                Season <b class="text-white">{{ inspectorData.live_intel.tennis_surface_records.away.season_wl }}</b>
                (Hard {{ inspectorData.live_intel.tennis_surface_records.away.hard_wl }} · Indoor {{ inspectorData.live_intel.tennis_surface_records.away.indoor_wl }} · Clay {{ inspectorData.live_intel.tennis_surface_records.away.clay_wl }})
              </span>
            </div>
            <div v-if="inspectorData.live_intel?.home_injuries?.length" class="text-slate-300">
              <b class="text-rose-300">{{ inspectorData.home }} Missing ({{ inspectorData.live_intel.home_injuries.length }}):</b>
              <span class="ml-1 text-slate-400">{{ inspectorData.live_intel.home_injuries.slice(0, 6).join(', ') }}</span>
            </div>
            <div v-if="inspectorData.live_intel?.away_injuries?.length" class="text-slate-300">
              <b class="text-rose-300">{{ inspectorData.away }} Missing ({{ inspectorData.live_intel.away_injuries.length }}):</b>
              <span class="ml-1 text-slate-400">{{ inspectorData.live_intel.away_injuries.slice(0, 6).join(', ') }}</span>
            </div>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
            <div>
              <div class="flex items-center gap-2.5 mb-2">
                <div
                  v-if="inspectorData.home_headshot_url"
                  class="w-9 h-9 rounded-xl border-2 border-sky-400/50 bg-slate-900/90 shrink-0 overflow-hidden flex items-center justify-center"
                >
                  <img
                    :src="inspectorData.home_headshot_url"
                    :alt="inspectorData.home"
                    class="w-full h-full"
                    :class="inspectorData.home_is_club ? 'object-contain p-1' : 'object-cover object-top rounded-[9px]'"
                  />
                </div>
                <b class="text-white">{{ inspectorData.home }} — Last 6</b>
              </div>
              <div v-if="!inspectorData.form_home?.length" class="text-slate-300">No recent matches in DB</div>
              <div
                v-for="(m, i) in inspectorData.form_home"
                :key="i"
                class="flex justify-between items-center py-1.5 border-b border-slate-800"
              >
                <span class="inline-flex items-center gap-1.5">
                  <span
                    class="w-[22px] h-[22px] rounded-[5px] inline-grid place-items-center text-[11px] font-bold border shrink-0 font-mono"
                    :class="getFormOutcomeSquareClass(m.result)"
                  >{{ m.result }}</span>
                  <span>{{ m.venue }} <span class="text-slate-400 font-normal">vs</span> <b>{{ m.opp }}</b></span>
                </span>
                <span class="font-mono tabular-nums text-slate-300">
                  <b :class="m.result === 'W' ? 'text-emerald-300' : m.result === 'L' ? 'text-rose-400' : 'text-amber-300'">{{ splitScoreAndInterim(m.score).main }}</b>
                  <span v-if="splitScoreAndInterim(m.score).interim" class="text-slate-400 ml-0.5">{{ splitScoreAndInterim(m.score).interim }}</span>
                  <span class="text-slate-400 ml-1">({{ m.date }})</span>
                </span>
              </div>
            </div>
            <div>
              <div class="flex items-center gap-2.5 mb-2">
                <div
                  v-if="inspectorData.away_headshot_url"
                  class="w-9 h-9 rounded-xl border-2 border-amber-400/50 bg-slate-900/90 shrink-0 overflow-hidden flex items-center justify-center"
                >
                  <img
                    :src="inspectorData.away_headshot_url"
                    :alt="inspectorData.away"
                    class="w-full h-full"
                    :class="inspectorData.away_is_club ? 'object-contain p-1' : 'object-cover object-top rounded-[9px]'"
                  />
                </div>
                <b class="text-white">{{ inspectorData.away }} — Last 6</b>
              </div>
              <div v-if="!inspectorData.form_away?.length" class="text-slate-300">No recent matches in DB</div>
              <div
                v-for="(m, i) in inspectorData.form_away"
                :key="i"
                class="flex justify-between items-center py-1.5 border-b border-slate-800"
              >
                <span class="inline-flex items-center gap-1.5">
                  <span
                    class="w-[22px] h-[22px] rounded-[5px] inline-grid place-items-center text-[11px] font-bold border shrink-0 font-mono"
                    :class="getFormOutcomeSquareClass(m.result)"
                  >{{ m.result }}</span>
                  <span>{{ m.venue }} <span class="text-slate-400 font-normal">vs</span> <b>{{ m.opp }}</b></span>
                </span>
                <span class="font-mono tabular-nums text-slate-300">
                  <b :class="m.result === 'W' ? 'text-emerald-300' : m.result === 'L' ? 'text-rose-400' : 'text-amber-300'">{{ splitScoreAndInterim(m.score).main }}</b>
                  <span v-if="splitScoreAndInterim(m.score).interim" class="text-slate-400 ml-0.5">{{ splitScoreAndInterim(m.score).interim }}</span>
                  <span class="text-slate-400 ml-1">({{ m.date }})</span>
                </span>
              </div>
            </div>
          </div>

          <div>
            <b class="block mb-1.5 text-white">Head-to-Head History ({{ inspectorData.h2h?.length || 0 }} Meetings)</b>
            <div
              v-if="inspectorData.h2h_edge && inspectorData.h2h_edge.total_meetings > 0"
              class="mb-2.5 p-2.5 rounded-xl bg-slate-900/75 border border-slate-800"
            >
              <div class="flex justify-between items-center text-[11px] font-bold font-mono tabular-nums mb-1.5">
                <span class="text-sky-300">
                  {{ inspectorData.home }}: {{ inspectorData.h2h_edge.home_wins }}W ({{ inspectorData.h2h_edge.home_win_pct }}%)
                </span>
                <span v-if="inspectorData.h2h_edge.draws > 0" class="text-slate-300">
                  {{ inspectorData.h2h_edge.draws }}D ({{ inspectorData.h2h_edge.draw_pct }}%)
                </span>
                <span class="text-amber-300">
                  {{ inspectorData.away }}: {{ inspectorData.h2h_edge.away_wins }}W ({{ inspectorData.h2h_edge.away_win_pct }}%)
                </span>
              </div>
              <div class="h-2 rounded-full bg-slate-950 overflow-hidden flex gap-0">
                <div
                  class="h-full bg-gradient-to-r from-sky-500 to-cyan-400"
                  :style="{ width: `${inspectorData.h2h_edge.home_win_pct}%` }"
                ></div>
                <div
                  v-if="inspectorData.h2h_edge.draw_pct > 0"
                  class="h-full bg-gradient-to-r from-slate-500 to-slate-400"
                  :style="{ width: `${inspectorData.h2h_edge.draw_pct}%` }"
                ></div>
                <div
                  class="h-full bg-gradient-to-r from-amber-500 to-rose-500"
                  :style="{ width: `${inspectorData.h2h_edge.away_win_pct}%` }"
                ></div>
              </div>
            </div>
            <div v-if="!inspectorData.h2h?.length" class="text-slate-300">First tracked meeting in current DB window.</div>
            <div
              v-for="(h, idx) in inspectorData.h2h"
              :key="idx"
              class="flex justify-between items-center py-1.5 border-b border-slate-800"
            >
              <span>
                <b v-if="getH2HWinnerSide(h) === 'H'" class="font-bold text-white">{{ h.home }}</b>
                <span v-else class="text-slate-300 font-normal">{{ h.home }}</span>
                <span class="text-slate-400 font-normal mx-1">vs</span>
                <b v-if="getH2HWinnerSide(h) === 'A'" class="font-bold text-white">{{ h.away }}</b>
                <span v-else class="text-slate-300 font-normal">{{ h.away }}</span>
              </span>
              <span class="font-mono tabular-nums">
                <b :class="getH2HScoreColorClass(h, inspectorData)">{{ splitScoreAndInterim(h.score).main }}</b>
              <span v-if=" splitScoreAndInterim(h.score).interim" class="text-slate-400 font-normal ml-1">{{ splitScoreAndInterim(h.score).interim }}</span>
                <span class="text-slate-400 font-normal ml-1">({{ h.date }})</span>
              </span>
            </div>
          </div>

          <!-- High-Potential Goalscorers & Card Recipients (Player Props) in Inspector Modal -->
          <div
            v-if="
              (inspectorData.player_props?.top_scorers?.length || inspectorData.player_props?.top_card_recipients?.length)
            "
            class="p-3.5 rounded-xl bg-slate-900/80 border border-amber-400/35 space-y-2.5 text-[11.5px]"
          >
            <b class="text-amber-300 block">Player Props — High-Potential Goalscorers &amp; Card Candidates</b>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div v-if="inspectorData.player_props?.top_scorers?.length" class="space-y-1.5">
                <span class="text-[10.5px] font-bold uppercase tracking-wider text-emerald-300 block">
                  ⚽ Anytime Goalscorer Candidates
                </span>
                <div
                  v-for="(sc, idxSc) in inspectorData.player_props.top_scorers.slice(0, 4)"
                  :key="idxSc"
                  class="p-2 rounded-lg bg-slate-950/90 border border-slate-800 flex items-center justify-between gap-2"
                >
                  <div>
                    <b class="text-white">{{ sc.player }}</b>
                    <span class="text-slate-400 text-[10.5px] ml-1">({{ sc.team }} · {{ sc.position }})</span>
                    <div class="text-slate-400 font-mono text-[10px]">
                      {{ sc.goals }}G in {{ sc.matches }}m ({{ sc.goals_per_90 }}/90m<template v-if="sc.first_goals"> · {{ sc.first_goals }}× 1stG</template>)
                    </div>
                  </div>
                  <span class="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-400/40 font-mono font-bold text-[10.5px] whitespace-nowrap">
                    {{ Math.round(Number(sc.anytime_prob || 0.35) * 100) }}% · Fair @{{ Number(sc.fair_odds || 2.8).toFixed(2) }}
                  </span>
                </div>
              </div>
              <div v-if="inspectorData.player_props?.top_card_recipients?.length" class="space-y-1.5">
                <span class="text-[10.5px] font-bold uppercase tracking-wider text-amber-300 block">
                  🟨 Player To Be Booked (Card Risk)
                </span>
                <div
                  v-for="(cd, idxCd) in inspectorData.player_props.top_card_recipients.slice(0, 4)"
                  :key="idxCd"
                  class="p-2 rounded-lg bg-slate-950/90 border border-slate-800 flex items-center justify-between gap-2"
                >
                  <div>
                    <b class="text-white">{{ cd.player }}</b>
                    <span class="text-slate-400 text-[10.5px] ml-1">({{ cd.team }} · {{ cd.position }})</span>
                    <div class="text-slate-400 font-mono text-[10px]">
                      {{ cd.yellow_cards }}Y / {{ cd.red_cards }}R in {{ cd.matches }}m ({{ cd.cards_per_90 }}/90m)
                    </div>
                  </div>
                  <span class="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-400/40 font-mono font-bold text-[10.5px] whitespace-nowrap">
                    {{ Math.round(Number(cd.card_prob || 0.32) * 100) }}% · Fair @{{ Number(cd.fair_odds || 3.1).toFixed(2) }}
                  </span>
                </div>
              </div>
            </div>
          </div>

          <!-- Deep Quant & Long-Term H2H, 300+-Field Splits & Market Consensus in Inspector Modal -->
          <div
            v-if="inspectorData.deep_stats && inspectorData.deep_stats.available"
            class="p-3.5 rounded-xl bg-slate-900/80 border border-emerald-400/35 space-y-2.5 text-[11.5px]"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <b class="text-emerald-300">BetScout Deep Quant &amp; Long-Term H2H ({{ inspectorData.deep_stats.h2h_long_term?.span_years || '2012–2026' }})</b>
              <span v-if="inspectorData.deep_stats.h2h_long_term?.total_meetings" class="font-mono text-sky-300">
                {{ inspectorData.deep_stats.h2h_long_term.total_meetings }} H2H · Avg {{ inspectorData.deep_stats.h2h_long_term.avg_total_goals }}G · BTTS {{ inspectorData.deep_stats.h2h_long_term.btts_pct }}% · O2.5 {{ inspectorData.deep_stats.h2h_long_term.over_25_pct }}%
              </span>
            </div>
            <div v-if="inspectorData.deep_stats.key_insights?.length" class="space-y-1">
              <div
                v-for="(ins, idxIns) in inspectorData.deep_stats.key_insights.slice(0, 6)"
                :key="idxIns"
                class="text-slate-200 flex items-start gap-1.5"
              >
                <span class="text-emerald-400 font-bold">◆</span>
                <span>{{ ins }}</span>
              </div>
            </div>
            <div
              v-if="inspectorData.deep_stats.team_splits?.home || inspectorData.deep_stats.team_splits?.away"
              class="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1 font-mono text-[11px]"
            >
              <div v-if="inspectorData.deep_stats.team_splits?.home" class="p-2 rounded-lg bg-slate-950/90 border border-slate-800">
                <b class="text-sky-300 block mb-0.5">{{ inspectorData.home }} Season Splits</b>
                <div class="text-slate-300">
                  O2.5: {{ inspectorData.deep_stats.team_splits.home.goals_Toggle?.over_25_pct }}% ·
                  BTTS: {{ inspectorData.deep_stats.team_splits.home.goals_Toggle?.btts_pct }}% ·
                  1H O0.5: {{ inspectorData.deep_stats.team_splits.home.half_splits?.ht_over_05_pct }}%
                </div>
                <div class="text-slate-400">
                  Corners: {{ inspectorData.deep_stats.team_splits.home.corners_and_cards?.corners_per_game }}/g ·
                  Cards: {{ inspectorData.deep_stats.team_splits.home.corners_and_cards?.cards_per_game }}/g
                </div>
              </div>
              <div v-if="inspectorData.deep_stats.team_splits?.away" class="p-2 rounded-lg bg-slate-950/90 border border-slate-800">
                <b class="text-amber-300 block mb-0.5">{{ inspectorData.away }} Season Splits</b>
                <div class="text-slate-300">
                  O2.5: {{ inspectorData.deep_stats.team_splits.away.goals_Toggle?.over_25_pct }}% ·
                  BTTS: {{ inspectorData.deep_stats.team_splits.away.goals_Toggle?.btts_pct }}% ·
                  1H O0.5: {{ inspectorData.deep_stats.team_splits.away.half_splits?.ht_over_05_pct }}%
                </div>
                <div class="text-slate-400">
                  Corners: {{ inspectorData.deep_stats.team_splits.away.corners_and_cards?.corners_per_game }}/g ·
                  Cards: {{ inspectorData.deep_stats.team_splits.away.corners_and_cards?.cards_per_game }}/g
                </div>
              </div>
            </div>
          </div>
        </div>
          </div>
          <!-- Muted Dark-Blue Vertical Scrollbar Rail (shown only on overflow) -->
          <div
            v-if="inspectorScrollShow"
            class="w-1.5 rounded-full bg-slate-950/80 border border-slate-800/80 relative shrink-0 ml-1 my-0.5 overflow-hidden cursor-pointer select-none"
            aria-hidden="true"
            @mousedown="onInspectorRailMouseDown"
          >
            <div
              class="w-full rounded-full bg-[#243b5e] hover:bg-[#31507e] transition-[top,height,background-color] duration-100"
              :style="{
                position: 'absolute',
                left: '0',
                top: `${inspectorThumbTopPct}%`,
                height: `${inspectorThumbHeightPct}%`,
              }"
            ></div>
          </div>
        </div>
      </div>
    </div>

    <!-- MODAL 2: ON-DEMAND LIVE MATCHUP & TEAM/PLAYER QUANT ANALYZER -->
    <div
      v-if="analyzerModalOpen"
      class="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"
      @click.self="analyzerModalOpen = false"
    >
      <div class="card-surface rounded-2xl max-w-[780px] w-full max-h-[86vh] flex flex-col overflow-hidden p-5">
        <!-- Fixed Modal Header -->
        <div class="flex flex-wrap justify-between items-center gap-2 mb-3 pb-2.5 border-b border-slate-700 shrink-0">
          <div>
            <b class="inline-flex items-center gap-1.5 text-sm text-emerald-300">
              <Icon :icon="analyzerMode === 'entity' ? 'fa6-solid:user-shield' : 'fa6-solid:magnifying-glass'" class="w-4 h-4" />
              <span>
                {{
                  analyzerMode === 'entity'
                    ? 'On-Demand Team & Player Quantitative Scout'
                    : 'On-Demand Any-Matchup Live Analyzer'
                }}
              </span>
            </b>
            <div class="text-slate-300 text-[11px] mt-0.5">
              {{
                analyzerMode === 'entity'
                  ? 'Inspect Elo rating, Last-10 / Last-5 form, Home/Away splits, scoring margin, active picks & Ledger ROI for any team or player'
                  : 'Analyze any matchup across Football, Tennis & 10 sports — live bookmaker odds, Last-5 form, H2H, rest & 3-market verdicts'
              }}
            </div>
          </div>
          <div class="flex items-center gap-1.5">
            <button
              type="button"
              class="btn-press h-8 px-2.5 rounded-lg text-[11px] font-bold border inline-flex items-center gap-1.5"
              :class="
                analyzerMode === 'matchup'
                  ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50'
                  : 'bg-slate-900 text-slate-300 border-slate-700 hover:text-white'
              "
              @click="switchAnalyzerMode('matchup')"
            >
              <Icon icon="fa6-solid:magnifying-glass" class="w-3 h-3" />
              <span>Matchup (A vs B)</span>
            </button>
            <button
              type="button"
              class="btn-press h-8 px-2.5 rounded-lg text-[11px] font-bold border inline-flex items-center gap-1.5"
              :class="
                analyzerMode === 'entity'
                  ? 'bg-sky-500/20 text-sky-300 border-sky-400/50'
                  : 'bg-slate-900 text-slate-300 border-slate-700 hover:text-white'
              "
              @click="switchAnalyzerMode('entity')"
            >
              <Icon icon="fa6-solid:user-shield" class="w-3 h-3" />
              <span>Team / Player Scout</span>
            </button>
            <button
              type="button"
              class="btn-press h-8 px-3 rounded-lg bg-slate-900 text-slate-200 border border-slate-700 text-xs font-semibold leading-none inline-flex items-center justify-center gap-1.5"
              @click="analyzerModalOpen = false"
            >
              <span>Close</span>
              <Icon icon="fa6-solid:xmark" class="w-3.5 h-3.5 shrink-0" />
            </button>
          </div>
        </div>

        <!-- Search Input + Quick Presets -->
        <div class="shrink-0 mb-3 space-y-2">
          <div class="flex gap-2">
            <input
              v-model="analyzerQuery"
              type="search"
              :placeholder="
                analyzerMode === 'entity'
                  ? 'Enter team or player name (e.g. Paris Saint-Germain, Daniil Medvedev, Sporting CP, Sweden)...'
                  : 'Enter two teams or players separated by vs (e.g. Bayern Munich vs Borussia Dortmund, Medvedev vs Norrie)...'
              "
              class="flex-1 h-9 bg-slate-950 text-white border border-slate-700 rounded-lg px-3 text-xs"
              @keydown.enter="runLiveAnalyzer()"
            />
            <button
              type="button"
              class="btn-press h-9 px-3.5 rounded-lg bg-sky-500/20 text-sky-300 border border-sky-400/50 text-xs font-bold leading-none inline-flex items-center justify-center gap-1.5 whitespace-nowrap"
              @click="runLiveAnalyzer()"
            >
              <Icon icon="fa6-solid:bolt" class="w-3.5 h-3.5 shrink-0" />
              <span>{{ analyzerMode === 'entity' ? 'Scout Team / Player' : 'Analyze Matchup' }}</span>
            </button>
          </div>
          <div class="flex flex-wrap items-center gap-1.5 text-[10.5px]">
            <span class="text-slate-400 font-semibold">Quick Try:</span>
            <template v-if="analyzerMode === 'entity'">
              <button
                v-for="sampleEnt in ['Paris Saint-Germain', 'Daniil Medvedev', 'Boston Celtics', 'Tampa Bay Lightning', 'Minnesota Vikings', 'Los Angeles Dodgers', 'Bayern Munich']"
                :key="sampleEnt"
                type="button"
                class="px-2 py-0.5 rounded-md bg-slate-900/90 hover:bg-slate-800 text-sky-300 border border-slate-700/80 font-medium"
                @click="runQuickAnalyzerSample(sampleEnt, 'entity')"
              >
                {{ sampleEnt }}
              </button>
            </template>
            <template v-else>
              <button
                v-for="sampleMatch in ['Bayern Munich vs Borussia Dortmund', 'Carlos Alcaraz vs Taylor Fritz', 'Boston Celtics vs Milwaukee Bucks', 'Minnesota Wild vs San Jose Sharks', 'Los Angeles Rams vs Los Angeles Chargers', 'Los Angeles Dodgers vs Milwaukee Brewers']"
                :key="sampleMatch"
                type="button"
                class="px-2 py-0.5 rounded-md bg-slate-900/90 hover:bg-slate-800 text-emerald-300 border border-slate-700/80 font-medium"
                @click="runQuickAnalyzerSample(sampleMatch, 'matchup')"
              >
                {{ sampleMatch }}
              </button>
            </template>
          </div>
        </div>

        <!-- Scrollable Body with Overflow-Only Muted Dark-Blue Vertical Scrollbar -->
        <div class="relative flex-1 min-h-0 flex">
          <div
            ref="analyzerScrollRef"
            class="custom-scrollbar flex-1 min-h-0"
            :class="analyzerScrollShow ? 'pr-2.5' : ''"
            @scroll="updateAnalyzerScrollbar"
          >
            <div v-if="analyzerLoading" class="py-8 flex flex-col items-center justify-center gap-2.5 text-slate-300">
              <div class="inline-flex items-center gap-2 text-xs font-semibold text-sky-300">
                <Icon icon="fa6-solid:arrows-rotate" class="w-4 h-4 animate-spin text-sky-400" />
                <span>Running quantitative model, Elo state, Last-10 form &amp; market calibration...</span>
              </div>
            </div>

            <div
              v-else-if="analyzerResult && !analyzerResult.ok"
              class="p-4 rounded-xl bg-rose-500/10 border border-rose-400/40 text-rose-200 text-xs"
            >
              <b>Could not analyze query:</b> {{ analyzerResult.error || 'No matching records found.' }}
            </div>

            <!-- VIEW A: INDIVIDUAL TEAM / PLAYER SCOUTING DOSSIER -->
            <div v-else-if="analyzerResult && analyzerResult.mode === 'entity'" class="space-y-3">
              <!-- Verdict Banner -->
              <div
                class="p-3 rounded-xl border"
                :class="
                  analyzerResult.verdict_level === 'strong_bet'
                    ? 'bg-emerald-500/12 border-emerald-400/50 text-emerald-200'
                    : analyzerResult.verdict_level === 'lean_bet'
                      ? 'bg-sky-500/12 border-sky-400/50 text-sky-200'
                      : 'bg-amber-500/12 border-amber-400/50 text-amber-200'
                "
              >
                <div class="font-extrabold text-xs sm:text-sm">{{ analyzerResult.verdict }}</div>
                <div v-if="analyzerResult.best_markets" class="text-[11px] text-slate-200 mt-1">
                  <b>Recommended Markets:</b> {{ analyzerResult.best_markets }}
                </div>
              </div>

              <!-- Entity Identity & Last-5 Strip Header -->
              <div class="p-3.5 rounded-xl bg-slate-950/90 border border-slate-800 flex flex-wrap items-center justify-between gap-3">
                <div class="flex items-center gap-3">
                  <div
                    v-if="analyzerResult.logo_url"
                    class="w-11 h-11 rounded-xl bg-slate-900/95 border border-slate-700/80 p-1.5 flex items-center justify-center shrink-0"
                  >
                    <img :src="analyzerResult.logo_url" :alt="analyzerResult.entity_name" class="w-full h-full object-contain" />
                  </div>
                  <div>
                    <div class="flex flex-wrap items-center gap-2">
                      <span class="text-base font-extrabold text-white">{{ analyzerResult.entity_name }}</span>
                      <span class="px-2 py-0.5 rounded-full text-[10.5px] font-bold border" :class="getSportBadgeTheme(analyzerResult.sport)">
                        {{ analyzerResult.league_label || analyzerResult.sport }}
                      </span>
                      <span class="px-2 py-0.5 rounded-md bg-slate-900 border border-slate-700 text-[10.5px] font-mono text-sky-300">
                        Elo <b>{{ analyzerResult.elo_rating }}</b>
                      </span>
                      <span
                        v-if="analyzerResult.current_streak"
                        class="px-2 py-0.5 rounded-md text-[10.5px] font-bold font-mono"
                        :class="
                          String(analyzerResult.current_streak).endsWith('W')
                            ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-400/40'
                            : String(analyzerResult.current_streak).endsWith('L')
                              ? 'bg-rose-500/20 text-rose-300 border border-rose-400/40'
                              : 'bg-amber-500/20 text-amber-300 border border-amber-400/40'
                        "
                      >
                        Streak: {{ analyzerResult.current_streak }}
                      </span>
                      <span
                        v-if="analyzerResult.favorite_reliability"
                        class="px-2 py-0.5 rounded-md text-[10.5px] font-bold font-mono border"
                        :class="
                          analyzerResult.favorite_reliability.is_overestimated
                            ? 'bg-rose-500/20 text-rose-300 border-rose-400/50'
                            : analyzerResult.favorite_reliability.gap_pp >= 3
                              ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50'
                              : 'bg-slate-900 text-slate-300 border-slate-700'
                        "
                      >
                        Fav: {{ analyzerResult.favorite_reliability.wins }}W-{{ analyzerResult.favorite_reliability.losses }}L ({{ analyzerResult.favorite_reliability.gap_pp >= 0 ? '+' : '' }}{{ analyzerResult.favorite_reliability.gap_pp }}pp · ROI {{ analyzerResult.favorite_reliability.roi_pct >= 0 ? '+' : '' }}{{ analyzerResult.favorite_reliability.roi_pct }}%)
                      </span>
                    </div>
                    <div class="text-[11px] text-slate-400 mt-0.5">
                      {{ analyzerResult.total_matches }} Historical Matches Tracked · Overall Win Rate:
                      <b class="text-slate-200">{{ analyzerResult.win_rate_all_pct }}%</b>
                      <template v-if="analyzerResult.rest_hours_since_last !== null && analyzerResult.rest_hours_since_last !== undefined">
                        · Last Match: <b class="text-sky-300">{{ analyzerResult.rest_hours_since_last }}h ago</b>
                      </template>
                    </div>
                  </div>
                </div>

                <!-- Last-5 W/D/L Pills -->
                <div v-if="analyzerResult.last5_strip?.length" class="flex items-center gap-1">
                  <span class="text-[10.5px] text-slate-400 mr-1 font-semibold">Last 5:</span>
                  <span
                    v-for="(resC, idxS) in analyzerResult.last5_strip"
                    :key="idxS"
                    class="w-6 h-6 rounded-md inline-flex items-center justify-center text-[11px] font-extrabold border"
                    :class="
                      resC === 'W'
                        ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50'
                        : resC === 'D'
                          ? 'bg-amber-500/20 text-amber-300 border-amber-400/50'
                          : 'bg-rose-500/20 text-rose-300 border-rose-400/50'
                    "
                  >
                    {{ resC }}
                  </span>
                </div>
              </div>

              <!-- 4-Tile KPI Strip -->
              <div class="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                <div class="p-2.5 rounded-xl bg-slate-950/90 border border-slate-800">
                  <div class="text-[10px] uppercase font-bold text-slate-400">Last-10 Form</div>
                  <div class="text-sm font-extrabold text-emerald-300 font-mono mt-0.5">
                    {{ analyzerResult.last10_record }} ({{ analyzerResult.win_rate_last10_pct }}%)
                  </div>
                  <div class="text-[10.5px] text-slate-400 mt-0.5">Last-5: {{ analyzerResult.win_rate_last5_pct }}% WR</div>
                </div>
                <div class="p-2.5 rounded-xl bg-slate-950/90 border border-slate-800">
                  <div class="text-[10px] uppercase font-bold text-slate-400">Venue Splits</div>
                  <div class="text-[11px] font-bold text-slate-200 font-mono mt-0.5">H: {{ analyzerResult.home_record }}</div>
                  <div class="text-[11px] font-bold text-slate-300 font-mono mt-0.5">A: {{ analyzerResult.away_record }}</div>
                </div>
                <div class="p-2.5 rounded-xl bg-slate-950/90 border border-slate-800">
                  <div class="text-[10px] uppercase font-bold text-slate-400">Scoring &amp; Dominance</div>
                  <div class="text-sm font-extrabold text-sky-300 font-mono mt-0.5">
                    {{ analyzerResult.avg_scored }} – {{ analyzerResult.avg_conceded }}
                    <span :class="analyzerResult.avg_margin >= 0 ? 'text-emerald-300' : 'text-rose-400'">
                      ({{ analyzerResult.avg_margin >= 0 ? '+' : '' }}{{ analyzerResult.avg_margin }})
                    </span>
                  </div>
                  <div class="text-[10.5px] text-slate-400 mt-0.5">
                    <template v-if="analyzerResult.avg_sot_diff !== null && analyzerResult.avg_sot_diff !== undefined">
                      SoT Diff: <b>{{ analyzerResult.avg_sot_diff >= 0 ? '+' : '' }}{{ analyzerResult.avg_sot_diff }}/gm</b>
                    </template>
                    <template v-else-if="analyzerResult.game_win_share_pct !== null && analyzerResult.game_win_share_pct !== undefined">
                      Game Share: <b>{{ analyzerResult.game_win_share_pct }}%</b>
                    </template>
                    <template v-else>Avg per match (Last 10)</template>
                  </div>
                </div>
                <div class="p-2.5 rounded-xl bg-slate-950/90 border border-slate-800">
                  <div class="text-[10px] uppercase font-bold text-slate-400">BetScout Ledger</div>
                  <div class="text-sm font-extrabold font-mono mt-0.5">
                    <span class="text-emerald-300">{{ analyzerResult.ledger_record?.wins || 0 }}W</span> –
                    <span class="text-rose-400">{{ analyzerResult.ledger_record?.losses || 0 }}L</span>
                  </div>
                  <div
                    class="text-[10.5px] font-mono font-bold mt-0.5"
                    :class="(analyzerResult.ledger_record?.profit_u || 0) >= 0 ? 'text-emerald-300' : 'text-rose-400'"
                  >
                    {{ (analyzerResult.ledger_record?.profit_u || 0) >= 0 ? '+' : '' }}{{ (analyzerResult.ledger_record?.profit_u || 0).toFixed(2) }}u Profit
                  </div>
                </div>
              </div>

              <!-- Quantitative Strengths & Risk Alerts -->
              <div v-if="analyzerResult.strengths?.length || analyzerResult.risks?.length" class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div v-if="analyzerResult.strengths?.length" class="p-3 rounded-xl bg-emerald-500/10 border border-emerald-400/35 space-y-1">
                  <div class="text-[11px] font-extrabold text-emerald-300 uppercase tracking-wider">Quantitative Strengths</div>
                  <div v-for="(st, iSt) in analyzerResult.strengths" :key="iSt" class="text-[11px] text-slate-200 flex items-start gap-1.5">
                    <span class="text-emerald-400 font-bold">✓</span>
                    <span>{{ st }}</span>
                  </div>
                </div>
                <div v-if="analyzerResult.risks?.length" class="p-3 rounded-xl bg-amber-500/10 border border-amber-400/35 space-y-1">
                  <div class="text-[11px] font-extrabold text-amber-300 uppercase tracking-wider">Risk &amp; Caution Signals</div>
                  <div v-for="(rk, iRk) in analyzerResult.risks" :key="iRk" class="text-[11px] text-slate-200 flex items-start gap-1.5">
                    <span class="text-amber-400 font-bold">⚠</span>
                    <span>{{ rk }}</span>
                  </div>
                </div>
              </div>

              <!-- Active Upcoming BetScout Picks Involving This Entity -->
              <div v-if="analyzerResult.upcoming_picks?.length" class="p-3 rounded-xl bg-slate-950/90 border border-emerald-400/40 space-y-2">
                <div class="text-xs font-extrabold text-emerald-300 flex items-center gap-1.5">
                  <Icon icon="fa6-solid:bolt" class="w-3.5 h-3.5" />
                  <span>Active BetScout Recommendations Involving {{ analyzerResult.entity_name }}</span>
                </div>
                <div
                  v-for="(up, iUp) in analyzerResult.upcoming_picks"
                  :key="iUp"
                  class="flex flex-wrap items-center justify-between gap-2 p-2.5 rounded-lg bg-slate-900/90 border border-slate-800 text-xs"
                >
                  <div>
                    <b class="text-white">{{ up.match }}</b>
                    <span class="text-slate-400 ml-1.5 text-[11px]">({{ up.competition }} · {{ up.date_local }})</span>
                    <div class="text-emerald-300 font-bold mt-0.5">
                      Pick: {{ up.pick_name }} · Win Prob {{ up.win_prob_pct }}% · Odds {{ up.odds_display || up.odds }}
                    </div>
                  </div>
                  <button
                    type="button"
                    class="btn-press px-2.5 py-1 rounded-lg bg-sky-500/20 text-sky-300 border border-sky-400/50 text-[11px] font-bold"
                    @click="runQuickAnalyzerSample(up.match, 'matchup')"
                  >
                    Analyze Matchup &rarr;
                  </button>
                </div>
              </div>

              <!-- Recent Matches Table -->
              <div v-if="analyzerResult.recent_matches?.length" class="p-3 rounded-xl bg-slate-950/90 border border-slate-800">
                <div class="text-xs font-extrabold text-slate-200 mb-2">
                  Recent Completed Matches ({{ analyzerResult.recent_matches.length }})
                </div>
                <div class="space-y-1.5">
                  <div
                    v-for="(rm, iRm) in analyzerResult.recent_matches"
                    :key="iRm"
                    class="flex flex-wrap items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-slate-900/75 border border-slate-800/80 text-[11px]"
                  >
                    <div class="flex items-center gap-2">
                      <span
                        class="w-5 h-5 rounded inline-flex items-center justify-center font-extrabold text-[10px]"
                        :class="
                          rm.result === 'W'
                            ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-400/40'
                            : rm.result === 'D'
                              ? 'bg-amber-500/20 text-amber-300 border border-amber-400/40'
                              : 'bg-rose-500/20 text-rose-300 border border-rose-400/40'
                        "
                      >
                        {{ rm.result }}
                      </span>
                      <span class="text-slate-400 font-mono">{{ rm.date }}</span>
                      <span class="text-slate-300">{{ rm.venue_tag }}</span>
                      <button
                        type="button"
                        class="text-white font-bold hover:text-sky-300 hover:underline text-left"
                        :title="`Scout ${rm.opponent}`"
                        @click="runQuickAnalyzerSample(rm.opponent, 'entity')"
                      >
                        {{ rm.opponent }}
                      </button>
                      <span class="text-slate-500 hidden sm:inline">({{ rm.league_label }})</span>
                    </div>
                    <div class="flex items-center gap-2 font-mono tabular-nums">
                      <span v-if="rm.odds_for" class="text-slate-400 text-[10.5px]">@{{ rm.odds_for.toFixed(2) }}</span>
                      <b class="text-slate-100">{{ rm.score }}</b>
                    </div>
                  </div>
                </div>
              </div>
            </div>

            <!-- VIEW B: MATCHUP ANALYZER DOSSIER (A vs B) -->
            <div v-else-if="analyzerResult && analyzerResult.ok" class="space-y-3">
              <!-- Verdict Banner -->
              <div
                class="p-3 rounded-xl border"
                :class="
                  analyzerResult.verdict_level === 'strong_bet'
                    ? 'bg-emerald-500/12 border-emerald-400/50 text-emerald-200'
                    : analyzerResult.verdict_level === 'lean_bet'
                      ? 'bg-sky-500/12 border-sky-400/50 text-sky-200'
                      : 'bg-amber-500/12 border-amber-400/50 text-amber-200'
                "
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div class="font-extrabold text-xs sm:text-sm">{{ analyzerResult.verdict }}</div>
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span
                      v-if="analyzerResult.edge_score"
                      class="px-2 py-0.5 rounded-full bg-sky-500/20 border border-sky-400/50 text-sky-200 text-[10.5px] font-extrabold font-mono"
                    >
                      EDGE SCORE {{ analyzerResult.edge_score }}/100
                    </span>
                    <span
                      v-if="analyzerResult.is_mispriced"
                      class="px-2 py-0.5 rounded-full bg-emerald-500/25 border border-emerald-400 text-emerald-200 text-[10.5px] font-extrabold"
                    >
                      💎 MISPRICED EDGE ({{ analyzerResult.fav_edge_pp >= 0 ? '+' : '' }}{{ analyzerResult.fav_edge_pp }}pp · EV
                      {{ analyzerResult.fav_ev_pct >= 0 ? '+' : '' }}{{ analyzerResult.fav_ev_pct }}%)
                    </span>
                    <button
                      type="button"
                      class="btn-press px-2.5 py-0.5 rounded-full bg-emerald-500/25 hover:bg-emerald-500/35 border border-emerald-400/60 text-emerald-200 text-[10.5px] font-extrabold inline-flex items-center gap-1"
                      @click="
                        saveComboToMyTickets(
                          `${analyzerResult.fav_name} ML (${analyzerResult.home} vs ${analyzerResult.away})`,
                          store.comboAllocBudget || 100,
                          Number(analyzerResult.fav_book_odds || analyzerResult.fav_fair_odds || 1.35),
                          [
                            {
                              match: `${analyzerResult.home} vs ${analyzerResult.away}`,
                              pick_name: `${analyzerResult.fav_name} ML`,
                              sport_cat: analyzerResult.sport || 'soccer',
                              odds: Number(analyzerResult.fav_book_odds || analyzerResult.fav_fair_odds || 1.35),
                              win_prob: Number(analyzerResult.fav_prob_pct || 70) / 100,
                            },
                          ],
                        )
                      "
                    >
                      <span>+ Track Pick</span>
                    </button>
                  </div>
                </div>
              </div>

              <!-- Warnings / Gate Alerts -->
              <div v-if="analyzerResult.warnings?.length" class="space-y-1.5">
                <div
                  v-for="(wMsg, idxW) in analyzerResult.warnings"
                  :key="idxW"
                  class="px-3 py-2 rounded-xl text-[11.5px] font-semibold border"
                  :class="
                    String(wMsg).includes('💎')
                      ? 'bg-emerald-500/12 border-emerald-400/45 text-emerald-200'
                      : 'bg-amber-500/12 border-amber-400/45 text-amber-200'
                  "
                >
                  {{ wMsg }}
                </div>
              </div>

              <!-- Competitor Comparison & Win Probability Bar -->
              <div class="p-3.5 rounded-xl bg-slate-950/90 border border-slate-800 space-y-3">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div class="flex items-center gap-2">
                    <button
                      type="button"
                      class="text-sm sm:text-base font-extrabold text-white hover:text-sky-300 hover:underline"
                      :title="`Scout ${analyzerResult.home}`"
                      @click="runQuickAnalyzerSample(analyzerResult.home, 'entity')"
                    >
                      {{ analyzerResult.home }}
                    </button>
                    <span class="text-slate-500 font-bold">vs</span>
                    <button
                      type="button"
                      class="text-sm sm:text-base font-extrabold text-white hover:text-sky-300 hover:underline"
                      :title="`Scout ${analyzerResult.away}`"
                      @click="runQuickAnalyzerSample(analyzerResult.away, 'entity')"
                    >
                      {{ analyzerResult.away }}
                    </button>
                  </div>
                  <div class="flex items-center gap-1.5 text-[11px] font-mono">
                    <span class="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-sky-300">
                      {{ String(analyzerResult.league || analyzerResult.sport || '').toUpperCase() }}
                    </span>
                    <span v-if="analyzerResult.h2h_summary" class="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                      H2H: {{ analyzerResult.h2h_summary }}
                    </span>
                  </div>
                </div>

                <!-- 2-Way Model Probability Progress Bar -->
                <div>
                  <div class="flex justify-between text-[11px] font-bold mb-1 tabular-nums">
                    <span class="text-emerald-300">
                      {{ analyzerResult.fav_name }}: {{ analyzerResult.fav_prob_pct }}% (Fair @{{ analyzerResult.fav_fair_odds }})
                    </span>
                    <span class="text-slate-300">
                      Market Implied: {{ analyzerResult.fav_mkt_prob_pct }}%
                      <template v-if="analyzerResult.fav_book_odds"> · Book @{{ Number(analyzerResult.fav_book_odds).toFixed(2) }}</template>
                    </span>
                  </div>
                  <div class="w-full h-2.5 rounded-full bg-slate-800 overflow-hidden flex">
                    <div
                      class="h-full bg-gradient-to-r from-emerald-400 to-sky-400"
                      :style="{ width: `${Math.min(95, Math.max(5, Number(analyzerResult.fav_prob_pct || 50)))}%` }"
                    ></div>
                  </div>
                </div>

                <!-- 4-Tile Matchup Metrics -->
                <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px]">
                  <div class="p-2 rounded-lg bg-slate-900/90 border border-slate-800">
                    <span class="text-slate-400 block text-[10px] uppercase font-bold">Elo Differential</span>
                    <b class="text-sky-300 font-mono">
                      {{ Number(analyzerResult.elo_diff_home || 0) >= 0 ? '+' : '' }}{{ analyzerResult.elo_diff_home || 0 }}
                    </b>
                  </div>
                  <div class="p-2 rounded-lg bg-slate-900/90 border border-slate-800">
                    <span class="text-slate-400 block text-[10px] uppercase font-bold">Bookmaker Odds</span>
                    <b class="text-amber-300 font-mono">
                      {{ analyzerResult.odds_home ? Number(analyzerResult.odds_home).toFixed(2) : '—' }} /
                      {{ analyzerResult.odds_away ? Number(analyzerResult.odds_away).toFixed(2) : '—' }}
                    </b>
                  </div>
                  <div class="p-2 rounded-lg bg-slate-900/90 border border-slate-800">
                    <span class="text-slate-400 block text-[10px] uppercase font-bold">Last-5 Win Rate</span>
                    <b class="text-emerald-300 font-mono">
                      {{ analyzerResult.p1_last5_pct !== null && analyzerResult.p1_last5_pct !== undefined ? `${analyzerResult.p1_last5_pct}%` : '—' }}
                      vs
                      {{ analyzerResult.p2_last5_pct !== null && analyzerResult.p2_last5_pct !== undefined ? `${analyzerResult.p2_last5_pct}%` : '—' }}
                    </b>
                  </div>
                  <div class="p-2 rounded-lg bg-slate-900/90 border border-slate-800">
                    <span class="text-slate-400 block text-[10px] uppercase font-bold">Rest / Turnaround</span>
                    <b class="text-slate-200 font-mono">
                      {{ analyzerResult.p1_rest_hours ? `${analyzerResult.p1_rest_hours}h` : 'Rested' }} vs
                      {{ analyzerResult.p2_rest_hours ? `${analyzerResult.p2_rest_hours}h` : 'Rested' }}
                    </b>
                  </div>
                </div>
                <!-- Sport-Specific Quantitative Telemetry & Set/Market Breakdown -->
                <div v-if="analyzerResult.sport_metrics?.length" class="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px] pt-1">
                  <div
                    v-for="(sm, iSm) in analyzerResult.sport_metrics"
                    :key="iSm"
                    class="p-2 rounded-lg bg-slate-900/95 border border-sky-500/30"
                  >
                    <span class="text-sky-300 block text-[10px] uppercase font-bold">{{ sm.label }}</span>
                    <b class="text-white font-mono text-[11px]">{{ sm.value }}</b>
                  </div>
                </div>
              </div>

              <!-- 3-Market Recommendations Grid -->
              <div v-if="analyzerResult.market_recommendations" class="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                <div class="p-3 rounded-xl bg-slate-950/90 border border-emerald-400/40">
                  <div class="text-[10px] uppercase font-extrabold text-emerald-300 tracking-wider mb-1">1. Primary ML / 1X2</div>
                  <div class="text-xs font-bold text-white leading-snug">{{ analyzerResult.market_recommendations.moneyline }}</div>
                </div>
                <div class="p-3 rounded-xl bg-slate-950/90 border border-sky-400/40">
                  <div class="text-[10px] uppercase font-extrabold text-sky-300 tracking-wider mb-1">2. Double Chance / Handicap</div>
                  <div class="text-xs font-bold text-white leading-snug">{{ analyzerResult.market_recommendations.handicap_shield }}</div>
                </div>
                <div class="p-3 rounded-xl bg-slate-950/90 border border-violet-400/40">
                  <div class="text-[10px] uppercase font-extrabold text-violet-300 tracking-wider mb-1">3. Totals &amp; Scores</div>
                  <div class="text-xs font-bold text-white leading-snug">{{ analyzerResult.market_recommendations.totals_cluster }}</div>
                </div>
              </div>

              <!-- Validated Secondary Event Market Opportunities (Spreads, Puck Lines, +1.5/-3.5 Games, Totals) -->
              <div
                v-if="analyzerResult.secondary_opportunities?.length"
                class="p-3 rounded-xl bg-slate-950/90 border border-fuchsia-400/40 space-y-2 text-[11px]"
              >
                <div class="font-extrabold text-fuchsia-300 uppercase tracking-wider">
                  High-Conviction Secondary Event Markets ({{ analyzerResult.secondary_opportunities.length }})
                </div>
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  <div
                    v-for="(sec, iSec) in analyzerResult.secondary_opportunities"
                    :key="iSec"
                    class="p-2.5 rounded-lg bg-slate-900/90 border border-slate-800 flex flex-col justify-between gap-1"
                  >
                    <div class="flex items-center justify-between gap-2">
                      <b class="text-white">{{ sec.pick_name }}</b>
                      <div class="flex items-center gap-1.5">
                        <span class="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-400/40 font-mono font-bold text-[10.5px]">
                          {{ (Number(sec.win_prob || 0) * 100).toFixed(1) }}% · @{{ Number(sec.odds || 1.5).toFixed(2) }}
                        </span>
                        <button
                          type="button"
                          class="btn-press px-2 py-0.5 rounded bg-sky-500/20 hover:bg-sky-500/30 border border-sky-400/50 text-sky-200 text-[10px] font-bold"
                          @click="
                            saveComboToMyTickets(
                              `${sec.pick_name} (${analyzerResult.home} vs ${analyzerResult.away})`,
                              store.comboAllocBudget || 100,
                              Number(sec.odds || 1.5),
                              [
                                {
                                  match: `${analyzerResult.home} vs ${analyzerResult.away}`,
                                  pick_name: sec.pick_name,
                                  sport_cat: analyzerResult.sport || 'soccer',
                                  odds: Number(sec.odds || 1.5),
                                  win_prob: Number(sec.win_prob || 0.65),
                                },
                              ],
                            )
                          "
                        >
                          + Track
                        </button>
                      </div>
                    </div>
                    <div class="text-slate-400 text-[10.5px]">{{ sec.rationale }}</div>
                  </div>
                </div>
              </div>

              <!-- High-Potential Goalscorers & Card Recipients in Live Matchup Analyzer -->
              <div
                v-if="
                  analyzerResult.player_props?.top_scorers?.length ||
                  analyzerResult.player_props?.top_card_recipients?.length
                "
                class="p-3 rounded-xl bg-slate-950/90 border border-amber-400/35 space-y-2 text-[11px]"
              >
                <b class="text-amber-300 uppercase tracking-wider block">
                  Player Props — Top Anytime Goalscorers &amp; Card Candidates
                </b>
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <div v-if="analyzerResult.player_props?.top_scorers?.length" class="space-y-1">
                    <span class="text-[10px] font-bold uppercase text-emerald-300 block">⚽ Anytime Scorer</span>
                    <div
                      v-for="(sc, iSc) in analyzerResult.player_props.top_scorers.slice(0, 3)"
                      :key="iSc"
                      class="p-1.5 rounded bg-slate-900 border border-slate-800 flex items-center justify-between gap-2"
                    >
                      <span class="truncate">
                        <b class="text-white">{{ sc.player }}</b>
                        <span class="text-slate-400 ml-1">({{ sc.goals }}G/{{ sc.matches }}m · {{ sc.goals_per_90 }}/90)</span>
                      </span>
                      <span class="font-mono font-bold text-emerald-300 shrink-0">
                        {{ Math.round(Number(sc.anytime_prob || 0.35) * 100) }}% (@{{ Number(sc.fair_odds || 2.8).toFixed(2) }})
                      </span>
                    </div>
                  </div>
                  <div v-if="analyzerResult.player_props?.top_card_recipients?.length" class="space-y-1">
                    <span class="text-[10px] font-bold uppercase text-amber-300 block">🟨 Card Candidate</span>
                    <div
                      v-for="(cd, iCd) in analyzerResult.player_props.top_card_recipients.slice(0, 3)"
                      :key="iCd"
                      class="p-1.5 rounded bg-slate-900 border border-slate-800 flex items-center justify-between gap-2"
                    >
                      <span class="truncate">
                        <b class="text-white">{{ cd.player }}</b>
                        <span class="text-slate-400 ml-1">({{ cd.yellow_cards }}Y/{{ cd.red_cards }}R in {{ cd.matches }}m)</span>
                      </span>
                      <span class="font-mono font-bold text-amber-300 shrink-0">
                        {{ Math.round(Number(cd.card_prob || 0.32) * 100) }}% (@{{ Number(cd.fair_odds || 3.1).toFixed(2) }})
                      </span>
                    </div>
                  </div>
                </div>
              </div>

              <!-- Long-Term H2H & Deep Quant Insights in Live Matchup Analyzer -->
              <div
                v-if="analyzerResult.deep_stats && analyzerResult.deep_stats.available"
                class="p-3 rounded-xl bg-slate-950/90 border border-emerald-400/35 space-y-2 text-[11px]"
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <b class="text-emerald-300 uppercase tracking-wider">BetScout Long-Term H2H &amp; Quant Signals</b>
                  <span v-if="analyzerResult.deep_stats.h2h_long_term?.total_meetings" class="font-mono text-sky-300">
                    {{ analyzerResult.deep_stats.h2h_long_term.total_meetings }} Meetings ({{ analyzerResult.deep_stats.h2h_long_term.span_years }}) ·
                    Avg {{ analyzerResult.deep_stats.h2h_long_term.avg_total_goals }}G ·
                    BTTS {{ analyzerResult.deep_stats.h2h_long_term.btts_pct }}% ·
                    O2.5 {{ analyzerResult.deep_stats.h2h_long_term.over_25_pct }}%
                  </span>
                </div>
                <div v-if="analyzerResult.deep_stats.key_insights?.length" class="space-y-1">
                  <div
                    v-for="(ins, iF) in analyzerResult.deep_stats.key_insights.slice(0, 5)"
                    :key="iF"
                    class="text-slate-200 flex items-start gap-1.5"
                  >
                    <span class="text-emerald-400 font-bold">◆</span>
                    <span>{{ ins }}</span>
                  </div>
                </div>
              </div>

              <!-- Quick Actions Footer: Scout Either Side or Open Full Match Inspector -->
              <div class="flex flex-wrap items-center justify-between gap-2 pt-1">
                <div class="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    class="btn-press px-2.5 py-1.5 rounded-lg bg-slate-900 text-sky-300 border border-slate-700 hover:border-sky-400 text-[11px] font-bold inline-flex items-center gap-1.5"
                    @click="runQuickAnalyzerSample(analyzerResult.home, 'entity')"
                  >
                    <Icon icon="fa6-solid:user-shield" class="w-3 h-3" />
                    <span>Scout {{ analyzerResult.home }}</span>
                  </button>
                  <button
                    type="button"
                    class="btn-press px-2.5 py-1.5 rounded-lg bg-slate-900 text-sky-300 border border-slate-700 hover:border-sky-400 text-[11px] font-bold inline-flex items-center gap-1.5"
                    @click="runQuickAnalyzerSample(analyzerResult.away, 'entity')"
                  >
                    <Icon icon="fa6-solid:user-shield" class="w-3 h-3" />
                    <span>Scout {{ analyzerResult.away }}</span>
                  </button>
                </div>
                <button
                  type="button"
                  class="btn-press px-3 py-1.5 rounded-lg bg-emerald-500/20 text-emerald-300 border border-emerald-400/50 text-[11px] font-bold inline-flex items-center gap-1.5"
                  @click="
                    analyzerModalOpen = false;
                    openMatchupModal(analyzerResult.home, analyzerResult.away, analyzerResult.league || '');
                  "
                >
                  <Icon icon="fa6-solid:chart-Simple" class="w-3 h-3" />
                  <span>Open Full H2H &amp; 28-Score Matrix &rarr;</span>
                </button>
              </div>
            </div>
          </div>

          <!-- Muted Dark-Blue Vertical Scrollbar Rail (shown only on overflow) -->
          <div
            v-if="analyzerScrollShow"
            class="w-1.5 rounded-full bg-slate-950/80 border border-slate-800/80 relative shrink-0 ml-1 my-0.5 overflow-hidden cursor-pointer select-none"
            aria-hidden="true"
            @mousedown="onAnalyzerRailMouseDown"
          >
            <div
              class="w-full rounded-full bg-[#243b5e] hover:bg-[#31507e] transition-[top,height,background-color] duration-100"
              :style="{
                position: 'absolute',
                left: '0',
                top: `${analyzerThumbTopPct}%`,
                height: `${analyzerThumbHeightPct}%`,
              }"
            ></div>
          </div>
        </div>
      </div>
    </div>

    <!-- MODAL 3: SHARE PICK & NOTIFICATION CARD GENERATOR -->
    <div
      v-if="shareModalOpen"
      class="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"
      @click.self="shareModalOpen = false"
    >
      <div class="card-surface rounded-2xl max-w-[720px] w-full max-h-[90vh] overflow-y-auto p-5">
        <div class="flex justify-between items-center mb-3 pb-2 border-b border-slate-700">
          <b class="inline-flex items-center gap-1.5 text-sm text-emerald-300">
            <Icon icon="fa6-solid:share-nodes" class="w-4 h-4" />
            <span>Share Pick &amp; High-Res Notification Card Publisher</span>
          </b>
          <button
            type="button"
            class="btn-press h-8 px-3 rounded-lg bg-slate-900 text-slate-200 border border-slate-700 text-xs font-semibold leading-none inline-flex items-center justify-center gap-1.5"
            @click="shareModalOpen = false"
          >
            <span>Close</span>
            <Icon icon="fa6-solid:xmark" class="w-3.5 h-3.5 shrink-0" />
          </button>
        </div>

        <div class="bg-slate-950 border border-slate-700 rounded-xl p-2.5 mb-3">
          <div class="flex justify-between items-center mb-1.5">
            <span class="text-[11px] font-bold text-sky-300">Generated Notification Card (1080×560)</span>
            <button
              type="button"
              class="btn-press h-7 inline-flex items-center justify-center gap-1.5 px-2.5 rounded-lg bg-slate-900 border border-slate-700 text-[11px] font-semibold leading-none"
              @click="downloadCanvasPng"
            >
              <Icon icon="fa6-solid:download" class="w-3 h-3 text-sky-400 shrink-0" />
              <span>Download Notification Card</span>
            </button>
          </div>
          <canvas
            ref="pickCardCanvasRef"
            width="1080"
            height="560"
            class="w-full h-auto rounded-lg border border-slate-700 block"
          ></canvas>
        </div>

        <textarea
          v-model="shareMessageText"
          rows="6"
          class="w-full bg-slate-950 text-slate-100 border border-slate-700 rounded-xl p-2.5 font-mono text-xs mb-3"
        ></textarea>

        <div class="flex justify-end gap-2">
          <button
            type="button"
            class="btn-press h-8 inline-flex items-center justify-center gap-1.5 px-3 rounded-lg bg-slate-900 border border-slate-700 text-xs font-semibold leading-none"
            @click="copyShareMessage"
          >
            <Icon icon="fa6-solid:copy" class="w-3.5 h-3.5 text-sky-400 shrink-0" />
            <span>Copy Text</span>
          </button>
          <button
            type="button"
            class="btn-press h-8 inline-flex items-center justify-center gap-1.5 px-3.5 rounded-lg bg-emerald-500/20 text-emerald-300 border border-emerald-400/50 text-xs font-semibold leading-none"
            @click="postShareToDiscord"
          >
            <Icon icon="fa6-solid:rocket" class="w-3.5 h-3.5 shrink-0" />
            <span>Send to Discord</span>
          </button>
        </div>
      </div>
    </div>

    <!-- MODAL 4: SETTINGS MODAL -->
    <div
      v-if="settingsModalOpen"
      class="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-3 sm:p-4"
      @click.self="settingsModalOpen = false"
    >
      <div class="card-surface rounded-2xl max-w-[640px] w-full max-h-[86vh] flex flex-col overflow-hidden p-4 sm:p-5">
        <div class="flex justify-between items-center mb-3 pb-2 border-b border-slate-700 shrink-0">
          <b class="inline-flex items-center gap-1.5 text-sm text-sky-300">
            <Icon icon="fa6-solid:gear" class="w-4 h-4 shrink-0" />
            <span>BetScout Settings, PWA Cache &amp; Sport Toggles</span>
          </b>
          <button
            type="button"
            class="btn-press h-8 px-3 rounded-lg bg-slate-900 text-slate-200 border border-slate-700 text-xs font-semibold leading-none inline-flex items-center justify-center gap-1.5 shrink-0"
            @click="settingsModalOpen = false"
          >
            <span>Close</span>
            <Icon icon="fa6-solid:xmark" class="w-3.5 h-3.5 shrink-0" />
          </button>
        </div>

        <div class="relative flex-1 min-h-0 flex">
          <div
            ref="settingsScrollRef"
            class="custom-scrollbar flex-1 min-h-0 space-y-4"
            :class="settingsScrollShow ? 'pr-2.5' : ''"
            @scroll="updateSettingsScrollbar"
          >
          <div class="p-3.5 bg-slate-950/90 border border-slate-700 rounded-xl">
            <b class="block text-emerald-300 mb-2">Active Sports On/Off Filter</b>
            <div class="grid grid-cols-2 sm:grid-cols-3 gap-2">
              <label
                v-for="(lbl, spKey) in sportToggleItems"
                :key="spKey"
                class="flex items-center gap-2 cursor-pointer text-xs"
              >
                <input
                  type="checkbox"
                  :checked="!store.disabledSports.has(spKey)"
                  class="accent-emerald-400"
                  @change="store.toggleSportEnabled(spKey)"
                />
                <Icon
                  :icon="SPORT_ICONIFY_NAMES[spKey] || 'fa6-solid:award'"
                  class="w-3.5 h-3.5"
                  :class="getSportIconColor(spKey)"
                />
                <span>{{ lbl }}</span>
              </label>
            </div>
          </div>

          <div class="p-3.5 bg-slate-950/90 border border-slate-700 rounded-xl flex justify-between items-center">
            <span>Display Timezone:</span>
            <div class="flex gap-1.5">
              <button
                type="button"
                class="btn-press px-2.5 py-1 rounded-lg text-xs font-semibold border"
                :class="
                  store.tzMode === 'local'
                    ? 'bg-sky-500/20 border-sky-400 text-sky-300'
                    : 'bg-slate-900 border-slate-700 text-slate-300'
                "
                @click="store.tzMode = 'local'"
              >
                Local ({{ store.timezone }})
              </button>
              <button
                type="button"
                class="btn-press px-2.5 py-1 rounded-lg text-xs font-semibold border"
                :class="
                  store.tzMode === 'utc'
                    ? 'bg-sky-500/20 border-sky-400 text-sky-300'
                    : 'bg-slate-900 border-slate-700 text-slate-300'
                "
                @click="store.tzMode = 'utc'"
              >
                UTC
              </button>
            </div>
          </div>

          <div class="p-3.5 bg-slate-950/90 border border-slate-700 rounded-xl flex flex-wrap justify-between items-center gap-2">
            <div>
              <b class="text-cyan-300 block">Local Cache &amp; Multi-Tier Data Cache</b>
              <span class="text-[11px] text-slate-300">
                Last cached snapshot: {{ store.lastLocalCacheTime || 'Active' }}
                <template v-if="store.gismoCache?.hit_rate_pct !== undefined">
                  · Cache Hit Rate: <b class="text-emerald-300">{{ store.gismoCache.hit_rate_pct }}%</b>
                  (L1: {{ store.gismoCache.l1_memory_entries || 0 }}, L2 Persistent: {{ store.gismoCache.l2_sqlite_entries || 0 }})
                </template>
              </span>
            </div>
            <button
              type="button"
              class="btn-press inline-flex items-center gap-1.5 px-3 py-1 rounded-lg text-xs font-bold bg-sky-500/20 text-sky-300 border border-sky-400/50"
              @click="store.fetchSnapshot()"
            >
              <Icon icon="fa6-solid:arrows-rotate" class="w-3.5 h-3.5" />
              <span>Force Refresh Snapshot</span>
            </button>
          </div>

          <!-- Quant API Key & Remote MCP Connection Panel -->
          <div class="p-3.5 bg-slate-950/90 border border-sky-500/40 rounded-xl space-y-2.5 text-xs">
            <div class="flex flex-wrap justify-between items-center gap-2">
              <b class="text-sky-300 inline-flex items-center gap-1.5">
                <Icon icon="fa6-solid:lock" class="w-3.5 h-3.5 text-amber-300" />
                <span>Tier 3 Quant API Key &amp; Remote MCP (`https://betscout.app/mcp`)</span>
              </b>
              <router-link
                to="/docs#mcp"
                class="text-[11px] font-bold text-emerald-300 hover:underline no-underline"
                @click="settingsModalOpen = false"
              >
                Full MCP &amp; User Guide &rarr;
              </router-link>
            </div>
            <div class="flex gap-2">
              <input
                v-model="apiKeyInput"
                type="text"
                placeholder="Paste your bs_live_... API key"
                class="flex-1 h-8 bg-slate-900 text-white border border-slate-700 rounded-lg px-2.5 font-mono text-xs"
              />
              <button
                type="button"
                class="btn-press h-8 px-3 rounded-lg bg-emerald-500/20 text-emerald-300 border border-emerald-400/50 text-xs font-semibold leading-none inline-flex items-center justify-center"
                @click="store.setCustomApiKey(apiKeyInput)"
              >
                Save Key
              </button>
              <button
                type="button"
                class="btn-press h-8 px-3 rounded-lg bg-sky-500/20 text-sky-300 border border-sky-400/50 text-xs font-semibold leading-none inline-flex items-center justify-center"
                @click="copyRemoteMcpConfig"
              >
                Copy MCP Config
              </button>
            </div>
          </div>

          <!-- Admin API Keys & Subscribers Provisioning Panel -->
          <div
            v-if="store.isAdmin"
            class="p-3.5 bg-slate-950/90 border border-amber-500/40 rounded-xl space-y-3 text-xs"
          >
            <div class="flex justify-between items-center">
              <b class="text-amber-300 inline-flex items-center gap-1.5">
                <Icon icon="fa6-solid:shield-halved" class="w-3.5 h-3.5" />
                <span>Admin · Issued API Keys ({{ store.monetizationCfg?.api_keys?.length || 0 }}) &amp; Subscribers</span>
              </b>
            </div>

            <div class="flex flex-wrap gap-2 items-center">
              <input
                v-model="newKeyEmail"
                type="email"
                placeholder="owner@email.com"
                class="flex-1 min-w-[160px] bg-slate-900 text-white border border-slate-700 rounded-lg px-2.5 py-1 text-xs"
              />
              <select
                v-model="newKeyTier"
                class="bg-slate-900 text-white border border-slate-700 rounded-lg px-2 py-1 text-xs font-semibold"
              >
                <option value="starter">starter (500/d)</option>
                <option value="pro">pro (5,000/d)</option>
                <option value="enterprise">enterprise (50,000/d)</option>
              </select>
              <input
                v-model="newKeyLabel"
                type="text"
                placeholder="Label (optional)"
                class="w-32 bg-slate-900 text-white border border-slate-700 rounded-lg px-2.5 py-1 text-xs"
              />
              <button
                type="button"
                class="btn-press px-3 py-1 rounded-lg bg-amber-500/20 text-amber-300 border border-amber-400/50 font-bold"
                @click="handleIssueAdminKey"
              >
                + Issue Key
              </button>
            </div>

            <div
              v-if="newlyIssuedPlainKey"
              class="p-2.5 rounded-lg bg-emerald-500/15 border border-emerald-400/50 flex justify-between items-center gap-2 font-mono text-[11px]"
            >
              <span class="text-emerald-200 break-all">
                New Key (copy now): <b class="text-white">{{ newlyIssuedPlainKey }}</b>
              </span>
              <button
                type="button"
                class="btn-press px-2.5 py-1 rounded bg-emerald-500/30 text-white font-bold shrink-0"
                @click="copyPlainKey(newlyIssuedPlainKey)"
              >
                Copy
              </button>
            </div>

            <div v-if="store.monetizationCfg?.api_keys?.length" class="max-h-36 overflow-y-auto divide-y divide-slate-800">
              <div
                v-for="k in store.monetizationCfg.api_keys"
                :key="k.key_id"
                class="py-1.5 flex justify-between items-center gap-2 font-mono text-[11px]"
              >
                <div>
                  <b class="text-sky-300">{{ k.key_prefix }}</b>
                  <span class="text-slate-300 ml-1.5">{{ k.owner_email }}</span>
                  <span class="ml-1.5 px-1.5 py-0.5 rounded bg-slate-800 text-amber-300 text-[10px]">{{ k.plan_tier }}</span>
                  <span class="text-slate-400 ml-1.5">{{ k.calls_today || 0 }} / {{ k.daily_limit }} today</span>
                </div>
                <button
                  v-if="k.active"
                  type="button"
                  class="btn-press px-2 py-0.5 rounded bg-rose-500/20 text-rose-300 border border-rose-400/40 text-[10px] font-bold"
                  @click="store.revokeAdminApiKey(k.key_id)"
                >
                  Revoke
                </button>
                <span v-else class="text-rose-400 text-[10px] font-bold">REVOKED</span>
              </div>
            </div>
          </div>
          </div>

          <!-- Muted Dark-Blue Vertical Scrollbar Rail (shown only on overflow) -->
          <div
            v-if="settingsScrollShow"
            class="w-1.5 rounded-full bg-slate-950/80 border border-slate-800/80 relative shrink-0 ml-1 my-0.5 overflow-hidden cursor-pointer select-none"
            aria-hidden="true"
            @mousedown="onSettingsRailMouseDown"
          >
            <div
              class="w-full rounded-full bg-[#243b5e] hover:bg-[#31507e] transition-[top,height,background-color] duration-100"
              :style="{
                position: 'absolute',
                left: '0',
                top: `${settingsThumbTopPct}%`,
                height: `${settingsThumbHeightPct}%`,
              }"
            ></div>
          </div>
        </div>
      </div>
    </div>

    <!-- MODAL 5: ACRONYMS, MARKETS & METRICS GLOSSARY -->
    <div
      v-if="glossaryModalOpen"
      class="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"
      @click.self="glossaryModalOpen = false"
    >
      <div class="card-surface rounded-2xl max-w-[780px] w-full max-h-[86vh] flex flex-col overflow-hidden p-5">
        <div class="flex flex-wrap justify-between items-center gap-2 mb-3 pb-2.5 border-b border-slate-700 shrink-0">
          <div>
            <b class="inline-flex items-center gap-1.5 text-sm text-sky-300">
              <Icon icon="fa6-solid:circle-question" class="w-4 h-4 text-sky-400" />
              <span>Betting Markets, Acronyms &amp; Metrics Glossary</span>
            </b>
            <div class="text-slate-300 text-[11px] mt-0.5">
              Quick reference for all market codes, sport stats, and quantitative terms used in BetScout
            </div>
          </div>
          <div class="flex items-center gap-2">
            <input
              v-model="glossarySearch"
              type="search"
              placeholder="Filter terms (e.g. DNB, TDs, CLV, PL)..."
              class="h-8 w-44 sm:w-56 bg-slate-950 text-white border border-slate-700 rounded-lg px-2.5 text-xs"
            />
            <button
              type="button"
              class="btn-press h-8 px-3 rounded-lg bg-slate-900 text-slate-200 border border-slate-700 text-xs font-semibold inline-flex items-center gap-1.5"
              @click="glossaryModalOpen = false"
            >
              <span>Close</span>
              <Icon icon="fa6-solid:xmark" class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        <div class="custom-scrollbar flex-1 min-h-0 overflow-y-auto space-y-4 pr-1 text-xs">
          <div
            v-for="sec in filteredGlossarySections"
            :key="sec.title"
            class="p-3.5 rounded-xl bg-slate-950/90 border border-slate-800"
          >
            <div class="text-xs font-extrabold text-emerald-300 uppercase tracking-wider mb-2">
              {{ sec.title }}
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <div
                v-for="item in sec.items"
                :key="item.term"
                class="p-2 rounded-lg bg-slate-900/90 border border-slate-800/90 flex flex-col gap-0.5"
              >
                <div class="flex items-center justify-between gap-2">
                  <b class="font-mono text-sky-300">{{ item.term }}</b>
                  <span class="text-[10px] px-1.5 py-0.2 rounded bg-slate-800 text-slate-300 font-semibold">{{ item.cat }}</span>
                </div>
                <div class="text-slate-200 text-[11px] leading-snug">{{ item.desc }}</div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { Icon } from '@iconify/vue';
import { useBetscoutStore } from '../stores/betscoutStore';
import {
  type BankerBoosterCombo,
  type BestBetItem,
  CLV_TOOLTIP,
  SPORT_CLEAN_LABELS,
  SPORT_ICONIFY_NAMES,
  computeEqualPayoutDutchSplit,
  formatLeagueBadgeLabel,
  getBadgeTooltipText,
  getCompetitionFlagIconify,
  getFormOutcomeSquareClass,
  getH2HScoreColorClass,
  getH2HWinnerSide,
  getSportBadgeTheme,
  getSportEmoji,
  getSportIconColor,
  getSportIconify,
  getTierBadgeClass,
  getWinProbBarColor,
  parseScorePredictionSegments,
  splitDateTimeParts,
  splitScoreAndInterim,
} from '../utils/formatters';
import { setupIconifyCollections } from '../utils/iconifySetup';
import ModelIntelligence from '../components/ModelIntelligence.vue';
import { type PickCardMeta, renderCanvasPickCard } from '../utils/canvasCard';

setupIconifyCollections();

const store = useBetscoutStore();
const currentYear = new Date().getFullYear();
const appVersion = typeof __APP_VERSION__ !== 'undefined' ? __APP_VERSION__ : '0.5.0';
const commitHash = typeof __COMMIT_HASH__ !== 'undefined' ? __COMMIT_HASH__ : 'dev';
const activeTab = ref<'picks' | 'studio' | 'ledger' | 'audit' | 'intel'>('picks');
const trackQuickInput = ref<string>('');
const betBudget = ref<number>(100);
const selectedDutchMatch = ref<string>('');
const dutchStake = ref<number>(25);

// Combo Cash-Out vs. DIY Hedge Calculator ("Combo Saver") state
const comboSaverStake = ref<number>(100);
const comboSaverPayout = ref<number>(453);
const comboSaverCashout = ref<number>(208);
const comboSaverOppOdds = ref<number>(2.00);
const comboSaverWinPct = ref<number>(52);

const comboSaverCalc = computed(() => {
  const stake = Math.max(1, Number(comboSaverStake.value || 100));
  const payout = Math.max(stake, Number(comboSaverPayout.value || 453));
  const cashout = Math.max(0, Number(comboSaverCashout.value || 208));
  const oppOdds = Math.max(1.05, Number(comboSaverOppOdds.value || 2.0));
  const winProb = Math.min(0.99, Math.max(0.01, Number(comboSaverWinPct.value || 52) / 100));

  const equalHedgeStake = payout / oppOdds;
  const equalPocketCash = payout - equalHedgeStake;
  const equalNetProfit = equalPocketCash - stake;
  const hedgeBeatsCashout = equalPocketCash - cashout;

  const freerollTargetNet = Math.max(0, (equalNetProfit) * 0.55);
  const freerollHedgeStake = (stake + freerollTargetNet) / Math.max(0.05, oppOdds - 1.0);
  const freerollMinProfit = freerollHedgeStake * (oppOdds - 1.0) - stake;
  const freerollMaxProfit = payout - stake - freerollHedgeStake;

  const impliedRideOdds = cashout > 0 ? payout / cashout : 1.0;
  const breakevenWinPct = cashout > 0 ? (cashout / payout) * 100 : 0;
  const rideEvEur = winProb * payout;
  const cashoutPenaltyPct = rideEvEur > 0 ? Math.max(0, ((rideEvEur - cashout) / rideEvEur) * 100) : 0;
  const recommendedAction =
    hedgeBeatsCashout >= 3
      ? 'DIY Hedge Beats Cash-Out'
      : winProb >= 0.75
        ? 'Ride or Partial Hedge'
        : 'Take Cash-Out';

  return {
    equalHedgeStake,
    equalPocketCash,
    equalNetProfit,
    hedgeBeatsCashout,
    freerollHedgeStake,
    freerollMinProfit,
    freerollMaxProfit,
    impliedRideOdds,
    breakevenWinPct,
    rideEvEur,
    cashoutPenaltyPct,
    recommendedAction,
  };
});

function sendComboToSaver(stake: number, fullPayout: number, finalLegOdds: number, finalLegWinPct: number) {
  comboSaverStake.value = Math.max(1, Math.round(Number(stake || 100)));
  comboSaverPayout.value = Math.max(2, Number(Number(fullPayout || 250).toFixed(2)));
  const legO = Math.max(1.08, Number(finalLegOdds || 1.35));
  const oppImplied = Math.max(0.06, 1.04 - 1.0 / legO);
  comboSaverOppOdds.value = Number(Math.max(1.15, Math.min(8.5, 1.0 / oppImplied)).toFixed(2));
  const wPct = Math.min(96, Math.max(15, Math.round(Number(finalLegWinPct || 68))));
  comboSaverWinPct.value = wPct;
  // Estimate typical bookmaker cash-out offer (~88% of current fair value prior to final leg)
  comboSaverCashout.value = Number(((fullPayout / legO) * 0.89).toFixed(2));
  activeTab.value = 'studio';
  store.showToast('Loaded combo into Combo Saver Hedge & Cash-Out Calculator!');
}

function saveComboToMyTickets(title: string, stakeEur: number, combinedOdds: number, legs: any[]) {
  const normLegs = (legs || []).filter(Boolean).map((l: any) => ({
    match: String(l.match || `${l.home || ''} vs ${l.away || ''}`),
    pick: String(l.pick_name || l.pick || ''),
    sport_cat: String(l.sport_cat || l.league || 'soccer'),
    odds: Number(l.odds || 1.3),
    win_prob: Number(l.win_prob || 0.72),
  }));
  if (!normLegs.length) return;
  store.addMyTicket({
    title,
    stakeEur: Number(stakeEur || 100),
    combinedOdds: Number(combinedOdds || 1.8),
    payoutEur: Number((Number(stakeEur || 100) * Number(combinedOdds || 1.8)).toFixed(2)),
    legs: normLegs,
  });
}

function selectTop90EdgeCombo() {
  const candidates = [...store.visibleBestBets]
    .filter((b: any) => Number(b.edge_score || 0) >= 88 && Number(b.odds || 0) >= 1.12 && Number(b.odds || 0) <= 1.65)
    .sort((a: any, b: any) => {
      const aFav = String(a.mispricing_drivers || '').includes('Fav ') ? 1 : 0;
      const bFav = String(b.mispricing_drivers || '').includes('Fav ') ? 1 : 0;
      if (aFav !== bFav) return bFav - aFav;
      return Number(b.edge_score || 0) - Number(a.edge_score || 0) || Number(b.win_prob || 0) - Number(a.win_prob || 0);
    });
  const within48h = (a: any, b: any): boolean => {
    const t1 = Date.parse(String(a?.date || ''));
    const t2 = Date.parse(String(b?.date || ''));
    if (Number.isNaN(t1) || Number.isNaN(t2)) return true;
    return Math.abs(t2 - t1) <= 54 * 3600 * 1000;
  };
  let bestCluster: any[] = [];
  for (const anchor of candidates) {
    const chosen: any[] = [];
    const usedMatches = new Set<string>();
    for (const c of candidates) {
      const mKey = String(c.match || '');
      if (!mKey || usedMatches.has(mKey) || !within48h(anchor, c)) continue;
      chosen.push(c);
      usedMatches.add(mKey);
      if (chosen.length >= 3) break;
    }
    if (chosen.length > bestCluster.length) {
      bestCluster = chosen;
      if (bestCluster.length >= 3) break;
    }
  }
  const chosen = bestCluster;
  if (!chosen.length) {
    store.showToast('No 88+/100 Edge Score picks match current filter.');
    return;
  }
  store.clearCustomSelection();
  for (const c of chosen) {
    store.toggleCustomMatch(c);
  }
  activeTab.value = 'studio';
  const combOdds = chosen.reduce((acc, x) => acc * Number(x.odds || 1.25), 1.0);
  const combProb = chosen.reduce((acc, x) => acc * Number(x.win_prob || 0.8), 1.0);
  store.showToast(
    `Selected Top ${chosen.length}-Leg 90+ Edge Combo (${combOdds.toFixed(2)}x · ${(combProb * 100).toFixed(1)}% Hit Prob)!`,
  );
}

const enrichedMyTickets = computed(() => {
  const allLedgerBets = store.paperLedger?.bets || [];
  return store.myTickets.map((tk) => {
    const gradedLegs = (tk.legs || []).map((lg) => {
      const mLow = String(lg.match || '').toLowerCase();
      const hitRow = allLedgerBets.find((b: any) => {
        const bMatch = `${b.home || ''} vs ${b.away || ''}`.toLowerCase();
        return bMatch && (bMatch === mLow || mLow.includes(String(b.home || '').toLowerCase()));
      });
      let status: 'PENDING' | 'LIVE' | 'WON' | 'LOST' = 'PENDING';
      let scoreStr = '';
      if (hitRow) {
        scoreStr = hitRow.live_score || hitRow.score_str || hitRow.settled_score || '';
        if (hitRow.status === 'SETTLED') {
          status = Number(hitRow.pnl_best || 0) > 0 ? 'WON' : 'LOST';
        } else if (hitRow.is_live || hitRow.status === 'LIVE') {
          status = 'LIVE';
        }
      }
      return { ...lg, status, scoreStr };
    });
    const wonCount = gradedLegs.filter((x) => x.status === 'WON').length;
    const liveCount = gradedLegs.filter((x) => x.status === 'LIVE').length;
    const lostCount = gradedLegs.filter((x) => x.status === 'LOST').length;
    const pendingLegs = gradedLegs.filter((x) => x.status === 'PENDING' || x.status === 'LIVE');
    const lastLeg = pendingLegs[pendingLegs.length - 1] || gradedLegs[gradedLegs.length - 1];
    const readyToHedge = gradedLegs.length >= 2 && lostCount === 0 && wonCount === gradedLegs.length - 1 && pendingLegs.length === 1;
    const lastLegOdds = Math.max(1.08, Number(lastLeg?.odds || 1.35));
    const oppImplied = Math.max(0.06, 1.04 - 1.0 / lastLegOdds);
    const oppOddsEst = Number(Math.max(1.15, Math.min(8.5, 1.0 / oppImplied)).toFixed(2));
    const diyHedgeStakeEur = Number((Number(tk.payoutEur || 200) / oppOddsEst).toFixed(2));
    const diyLockedNetProfitEur = Number((Number(tk.payoutEur || 200) - diyHedgeStakeEur - Number(tk.stakeEur || 100)).toFixed(2));
    // Compute current fair cash-out value based on remaining unsettled legs
    const remainingProductOdds = pendingLegs.reduce((acc, l) => acc * Math.max(1.05, Number(l.odds || 1.3)), 1.0);
    const fairCashoutEur = lostCount > 0 ? 0 : Number((Number(tk.payoutEur || 200) / remainingProductOdds).toFixed(2));
    const liveCashoutEstEur = lostCount > 0 ? 0 : Number((fairCashoutEur * 0.89).toFixed(2));
    return {
      ...tk,
      gradedLegs,
      wonCount,
      liveCount,
      readyToHedge,
      lastLegOdds,
      lastLegWinPct: Number((lastLeg?.win_prob || 0.7) * 100),
      oppOddsEst,
      diyHedgeStakeEur,
      diyLockedNetProfitEur,
      fairCashoutEur,
      liveCashoutEstEur,
    };
  });
});

// Sorting state for Best Bets Table
const sortKey = ref<'date' | 'comp' | 'match' | 'win_prob' | 'fair' | 'odds'>('date');
const sortDir = ref<'asc' | 'desc'>('asc');

function setBestBetsSort(key: 'date' | 'comp' | 'match' | 'win_prob' | 'fair' | 'odds') {
  if (sortKey.value === key) {
    sortDir.value = sortDir.value === 'asc' ? 'desc' : 'asc';
  } else {
    sortKey.value = key;
    sortDir.value = key === 'win_prob' ? 'desc' : 'asc';
  }
}

function sortInd(key: string): string {
  if (sortKey.value !== key) return '';
  return sortDir.value === 'asc' ? '▲' : '▼';
}

const sortedBestBets = computed(() => {
  const arr = [...store.visibleBestBets];
  const sgn = sortDir.value === 'asc' ? 1 : -1;
  arr.sort((a, b) => {
    if (sortKey.value === 'win_prob') return sgn * (Number(a.win_prob || 0) - Number(b.win_prob || 0));
    if (sortKey.value === 'fair') return sgn * (Number(a.min_fair_odds || 0) - Number(b.min_fair_odds || 0));
    if (sortKey.value === 'odds') return sgn * (Number(a.odds || 0) - Number(b.odds || 0));
    if (sortKey.value === 'comp')
      return sgn * String(a.competition || a.sport_league).localeCompare(String(b.competition || b.sport_league));
    if (sortKey.value === 'match') return sgn * String(a.match).localeCompare(String(b.match));
    return sgn * String(a.date).localeCompare(String(b.date));
  });
  return arr;
});

const customSlipCombinedOdds = computed(() => {
  const selected = store.visibleBestBets.filter((b) => store.isCustomBetSelected(b));
  if (!selected.length) return 1.0;
  return selected.reduce((acc, b) => acc * Number(b.odds || 1), 1.0);
});

function formatEuroSigned(amountEur: number): string {
  const val = Number(amountEur || 0);
  const sign = val >= 0 ? '+' : '-';
  return `${sign}€${Math.abs(val).toFixed(2)}`;
}

const liveInPlayOpportunities = computed(() => {
  const out: Array<{
    league: string;
    event_id: string;
    home: string;
    away: string;
    side: string;
    pickLabel: string;
    live_score: string;
    signalBadge: string;
    signalDetail: string;
  }> = [];
  for (const tr of store.liveBets) {
    let mom: Record<string, any> = {};
    if (tr.live_momentum && typeof tr.live_momentum === 'object') {
      mom = tr.live_momentum;
    } else if (typeof tr.live_momentum_json === 'string' && tr.live_momentum_json.trim().startsWith('{')) {
      try {
        mom = JSON.parse(tr.live_momentum_json);
      } catch (_) {}
    }
    const pickTeam = tr.pick_display || `${tr.side === 'H' ? tr.home : tr.away} (${tr.side})`;
    const sig = String(mom.signal || mom.goal_timing_signal || '').toUpperCase();
    const badge = String(mom.badge || mom.goal_timing_badge || '').trim();
    if (sig === 'SET1_DEFICIT_REBOUND_EDGE') {
      out.push({
        league: tr.league,
        event_id: tr.event_id,
        home: tr.home,
        away: tr.away,
        side: tr.side,
        pickLabel: pickTeam,
        live_score: tr.live_score || tr.score_str || 'LIVE',
        signalBadge: '🎾 SET-1 COMEBACK VALUE (~2.35x Live)',
        signalDetail: `Dropped close 1st set (${mom.set1_pick_games || 4}-${mom.set1_opp_games || 6}) · Pre-match ${mom.pre_win_prob_pct || 75}% Banker`,
      });
    } else if (sig.includes('REBOUND') || badge.toUpperCase().includes('REBOUND')) {
      out.push({
        league: tr.league,
        event_id: tr.event_id,
        home: tr.home,
        away: tr.away,
        side: tr.side,
        pickLabel: pickTeam,
        live_score: tr.live_score || tr.score_str || 'LIVE',
        signalBadge: badge || '🔥 DOMINANCE REBOUND EDGE',
        signalDetail:
          mom.sot_diff !== undefined
            ? `SoT ${mom.sot_for_pick}–${mom.sot_opp} (+${mom.sot_diff}) · Poss ${Math.round(Number(mom.poss_pct || 55))}%`
            : `Pre-Match Banker @ ${Number(tr.logged_best_odds || 1.3).toFixed(2)}`,
      });
    } else if (sig.includes('GOAL') || badge.toUpperCase().includes('GOAL')) {
      out.push({
        league: tr.league,
        event_id: tr.event_id,
        home: tr.home,
        away: tr.away,
        side: tr.side,
        pickLabel: pickTeam,
        live_score: tr.live_score || tr.score_str || 'LIVE',
        signalBadge: badge || '⚡ LIVE GOAL WINDOW EDGE',
        signalDetail: `High 15m scoring window active · Odds @ ${Number(tr.logged_best_odds || 1.3).toFixed(2)}`,
      });
    } else {
      out.push({
        league: tr.league,
        event_id: tr.event_id,
        home: tr.home,
        away: tr.away,
        side: tr.side,
        pickLabel: pickTeam,
        live_score: tr.live_score || tr.score_str || 'LIVE',
        signalBadge: Number(tr.live_pnl || 0) > 0 ? '🟢 IN-PLAY LEADING' : '⚡ ACTIVE IN-PLAY BANKER',
        signalDetail: `Logged @ ${Number(tr.logged_best_odds || 1.3).toFixed(2)} · Real-time telemetry active`,
      });
    }
  }
  return out;
});

// Modals state
const inspectorModalOpen = ref<boolean>(false);
const inspectorLoading = ref<boolean>(false);
const inspectorLockedPro = ref<boolean>(false);
const inspectorTitle = ref<string>('');
const inspectorData = ref<Record<string, any> | null>(null);
const inspectorScrollRef = ref<HTMLElement | null>(null);
const inspectorScrollShow = ref<boolean>(false);
const inspectorThumbTopPct = ref<number>(0);
const inspectorThumbHeightPct = ref<number>(35);

function updateInspectorScrollbar() {
  const el = inspectorScrollRef.value;
  if (!el) return;
  const sh = el.scrollHeight;
  const ch = el.clientHeight;
  if (sh <= ch + 4) {
    inspectorScrollShow.value = false;
    return;
  }
  inspectorScrollShow.value = true;
  const ratio = Math.max(0.16, Math.min(0.92, ch / sh));
  const maxScroll = Math.max(1, sh - ch);
  const progress = Math.max(0, Math.min(1, el.scrollTop / maxScroll));
  inspectorThumbHeightPct.value = ratio * 100;
  inspectorThumbTopPct.value = progress * (100 - ratio * 100);
}

function onInspectorRailMouseDown(ev: MouseEvent) {
  const rail = ev.currentTarget as HTMLElement | null;
  const el = inspectorScrollRef.value;
  if (!rail || !el) return;
  const applyFromClientY = (clientY: number) => {
    const rect = rail.getBoundingClientRect();
    const rel = Math.max(0, Math.min(1, (clientY - rect.top) / Math.max(1, rect.height)));
    el.scrollTop = rel * Math.max(0, el.scrollHeight - el.clientHeight);
    updateInspectorScrollbar();
  };
  applyFromClientY(ev.clientY);
  const onMove = (mEv: MouseEvent) => applyFromClientY(mEv.clientY);
  const onUp = () => {
    window.removeEventListener('mousemove', onMove);
    window.removeEventListener('mouseup', onUp);
  };
  window.addEventListener('mousemove', onMove);
  window.addEventListener('mouseup', onUp);
}

const analyzerModalOpen = ref<boolean>(false);
const analyzerMode = ref<'matchup' | 'entity'>('matchup');
const analyzerQuery = ref<string>('');
const analyzerLoading = ref<boolean>(false);
const analyzerResult = ref<Record<string, any> | null>(null);
const analyzerScrollRef = ref<HTMLElement | null>(null);
const analyzerScrollShow = ref<boolean>(false);
const analyzerThumbTopPct = ref<number>(0);
const analyzerThumbHeightPct = ref<number>(35);

function updateAnalyzerScrollbar() {
  const el = analyzerScrollRef.value;
  if (!el) return;
  const sh = el.scrollHeight;
  const ch = el.clientHeight;
  if (sh <= ch + 4) {
    analyzerScrollShow.value = false;
    return;
  }
  analyzerScrollShow.value = true;
  const ratio = Math.max(0.16, Math.min(0.92, ch / sh));
  const maxScroll = Math.max(1, sh - ch);
  const progress = Math.max(0, Math.min(1, el.scrollTop / maxScroll));
  analyzerThumbHeightPct.value = ratio * 100;
  analyzerThumbTopPct.value = progress * (100 - ratio * 100);
}

function onAnalyzerRailMouseDown(ev: MouseEvent) {
  const rail = ev.currentTarget as HTMLElement | null;
  const el = analyzerScrollRef.value;
  if (!rail || !el) return;
  const applyFromClientY = (clientY: number) => {
    const rect = rail.getBoundingClientRect();
    const rel = Math.max(0, Math.min(1, (clientY - rect.top) / Math.max(1, rect.height)));
    el.scrollTop = rel * Math.max(0, el.scrollHeight - el.clientHeight);
    updateAnalyzerScrollbar();
  };
  applyFromClientY(ev.clientY);
  const onMove = (mEv: MouseEvent) => applyFromClientY(mEv.clientY);
  const onUp = () => {
    window.removeEventListener('mousemove', onMove);
    window.removeEventListener('mouseup', onUp);
  };
  window.addEventListener('mousemove', onMove);
  window.addEventListener('mouseup', onUp);
}

const shareModalOpen = ref<boolean>(false);
const shareMessageText = ref<string>('');
const currentShareCardMeta = ref<PickCardMeta | null>(null);
const pickCardCanvasRef = ref<HTMLCanvasElement | null>(null);

const settingsModalOpen = ref<boolean>(false);
const glossaryModalOpen = ref<boolean>(false);
const glossarySearch = ref<string>('');

const GLOSSARY_SECTIONS = [
  {
    title: '1. Betting Markets & Sides',
    items: [
      { term: 'ML', cat: 'All Sports', desc: 'Moneyline (Match Winner). Team or player wins the game outright (incl. OT / extra innings).' },
      { term: '1X2', cat: 'Football / Handball', desc: '3-Way regulation result: 1 = Home Win, X = Draw, 2 = Away Win.' },
      { term: 'H / A / D', cat: 'All Sports', desc: 'Home (H), Away (A), or Draw (D) side indicator.' },
      { term: '1X / X2 (DC)', cat: 'Double Chance', desc: '1X = Home Win or Draw; X2 = Away Win or Draw. Wins on 2 of the 3 outcomes.' },
      { term: '1X/X2 & O1.5', cat: 'Football Combo', desc: 'Double Chance + Over 1.5 Goals (74.0% OOS WR). Wins on 1-1, 2-0, 2-1, 3-0, 2-2.' },
      { term: 'Win & O1.5', cat: 'Football Combo', desc: 'Team wins outright AND total goals ≥ 2 (66.7% OOS WR, +7.1% ROI).' },
      { term: 'Fade Trap', cat: 'Contrarian Edge', desc: 'Backs the underdog (Handicap +7.5 / 1X-X2 / +1.5) against an overestimated favorite with negative efficiency.' },
      { term: 'DNB', cat: 'Draw No Bet', desc: 'Team wins outright; if the match ends in a draw, 100% of your stake is refunded (Push).' },
      { term: '-1.0 AH', cat: 'Asian Handicap', desc: 'Wins if team wins by ≥2 goals; 100% stake refund (Push) if team wins by exactly 1 goal.' },
      { term: 'BTTS Yes / No', cat: 'Football', desc: 'Both Teams To Score (Yes = both teams score ≥1 goal; No = at least one clean sheet).' },
      { term: '1H Over 0.5', cat: 'Football', desc: 'At least 1 goal scored in the 1st Half (1-45+ min).' },
    ],
  },
  {
    title: '2. Sport-Specific Handicaps & Totals',
    items: [
      { term: '+1.5 Sets', cat: 'Tennis / TT', desc: 'Set Handicap: Player wins the match OR wins at least 1 set (2:3 in Bo5 / 1:2 in Bo3).' },
      { term: '2:0 Sets', cat: 'Tennis', desc: 'Player wins in straight sets (2 sets to 0).' },
      { term: '-3.5 Games', cat: 'Tennis', desc: 'Total games won minus opponent games won is ≥ 4 (e.g. 6-4, 6-4 = +4 games).' },
      { term: 'TDs / FGs', cat: 'NFL', desc: 'Touchdowns (6 pts + PAT) and Field Goals (3 pts). e.g. Over 3.5 TDs = ≥4 TDs in game; Over 2.5 FGs = ≥3 FGs.' },
      { term: '-2.5 / +7.5 (7.5:0 / 0:7.5)', cat: 'NFL / NBA', desc: 'Handicap: -2.5 (0:2.5 / 2.5:0) wins by ≥3 pts; +7.5 (7.5:0 / 0:7.5) wins if team wins OR loses by ≤7 pts.' },
      { term: '1X / X2 or +1.5 (1.5:0 / 0:1.5)', cat: 'NHL Hockey', desc: 'Double Chance 1X/X2 (wins or reaches OT) or Handicap +1.5 (wins or loses by 1 goal).' },
      { term: '+1.5 / -1.5 (1.5:0 / 0:1.5)', cat: 'Baseball', desc: 'Handicap (incl. extra innings): +1.5 covers outright win or 1-run loss; -1.5 requires winning by ≥2 runs.' },
    ],
  },
  {
    title: '3. Quantitative Model & Risk Metrics',
    items: [
      { term: 'Edge Score (0–100)', cat: 'Model Rating', desc: 'Unified 0-100 conviction score blending Win Prob, EV%, Model Edge, and Tier.' },
      { term: 'Win Prob vs Mkt', cat: 'Calibration', desc: 'Out-of-sample calibrated model probability vs. de-vigged bookmaker implied probability.' },
      { term: 'Fair Odds', cat: 'Pricing', desc: 'Minimum zero-margin decimal odds (1 / Win Prob). Any bookmaker price above Fair Odds is +EV.' },
      { term: 'EV%', cat: 'Expected Value', desc: '(Win Prob × Book Odds - 1) × 100%. Expected percentage profit per unit staked long-term.' },
      { term: 'EDGE +X.Xpp', cat: 'Mispricing', desc: 'Percentage-point gap between BetScout Model Probability and Bookmaker Implied Probability.' },
      { term: 'CLV%', cat: 'Closing Line Value', desc: '(Logged Odds / Closing Odds - 1) × 100%. Positive CLV proves you beat the closing market price.' },
      { term: '1/4 Kelly', cat: 'Bankroll', desc: 'Quarter-Kelly optimal stake sizing (capped at 2.0% of bankroll) to maximize growth with low drawdown.' },
      { term: 'top_8pct / top_15pct', cat: 'Conviction Tier', desc: 'Quantile tier of the 7-Factor Orthogonal Composite score (top 8%, 10%, 15%, or 25% of historical signals).' },
      { term: 'OOS WR', cat: 'Validation', desc: 'Out-of-Sample Win Rate verified on matches strictly after the model training cutoff.' },
    ],
  },
  {
    title: '4. Team, Player & Live Telemetry Stats',
    items: [
      { term: 'λ / μ (xG)', cat: 'Football', desc: 'Expected goals for Home (λ) and Away (μ) from bivariate Poisson / Dixon-Coles & shot quality.' },
      { term: 'SoT / SOG', cat: 'Football / NHL', desc: 'Shots on Target (Football) or Shots on Goal (NHL Hockey) per game.' },
      { term: 'YPP / Yds', cat: 'NFL', desc: 'Yards Per Play and Total Yards per game (core NFL trench-dominance indicators).' },
      { term: 'FG% / 3PT / TOV', cat: 'NBA', desc: 'Field Goal %, 3-Pointers made, and Turnover margin per game.' },
      { term: 'SurfElo / GameElo', cat: 'Tennis', desc: 'Surface-specific Elo (Hard, Indoor, Clay, Grass) and Game-Win-Share Elo rating.' },
      { term: 'H2H', cat: 'All Sports', desc: 'Head-to-Head historical record between the two teams or players.' },
      { term: 'T-60m XI Guard', cat: 'Football', desc: 'Automated check 60 minutes before kickoff verifying Starting GK, ≥50% defense & ≥45% attack share.' },
    ],
  },
];

const filteredGlossarySections = computed(() => {
  const q = glossarySearch.value.trim().toLowerCase();
  if (!q) return GLOSSARY_SECTIONS;
  return GLOSSARY_SECTIONS.map((sec) => ({
    ...sec,
    items: sec.items.filter(
      (it) =>
        it.term.toLowerCase().includes(q) ||
        it.cat.toLowerCase().includes(q) ||
        it.desc.toLowerCase().includes(q),
    ),
  })).filter((sec) => sec.items.length > 0);
});
const settingsScrollRef = ref<HTMLElement | null>(null);
const settingsScrollShow = ref<boolean>(false);
const settingsThumbTopPct = ref<number>(0);
const settingsThumbHeightPct = ref<number>(35);

function updateSettingsScrollbar() {
  const el = settingsScrollRef.value;
  if (!el) return;
  const sh = el.scrollHeight;
  const ch = el.clientHeight;
  if (sh <= ch + 4) {
    settingsScrollShow.value = false;
    return;
  }
  settingsScrollShow.value = true;
  const ratio = Math.max(0.16, Math.min(0.92, ch / sh));
  const maxScroll = Math.max(1, sh - ch);
  const progress = Math.max(0, Math.min(1, el.scrollTop / maxScroll));
  settingsThumbHeightPct.value = ratio * 100;
  settingsThumbTopPct.value = progress * (100 - ratio * 100);
}

function onSettingsRailMouseDown(ev: MouseEvent) {
  const rail = ev.currentTarget as HTMLElement | null;
  const el = settingsScrollRef.value;
  if (!rail || !el) return;
  const applyFromClientY = (clientY: number) => {
    const rect = rail.getBoundingClientRect();
    const rel = Math.max(0, Math.min(1, (clientY - rect.top) / Math.max(1, rect.height)));
    el.scrollTop = rel * Math.max(0, el.scrollHeight - el.clientHeight);
    updateSettingsScrollbar();
  };
  applyFromClientY(ev.clientY);
  const onMove = (mEv: MouseEvent) => applyFromClientY(mEv.clientY);
  const onUp = () => {
    window.removeEventListener('mousemove', onMove);
    window.removeEventListener('mouseup', onUp);
  };
  window.addEventListener('mousemove', onMove);
  window.addEventListener('mouseup', onUp);
}

function openSettingsModal() {
  settingsScrollShow.value = false;
  settingsModalOpen.value = true;
  void nextTick(() => {
    updateSettingsScrollbar();
    setTimeout(updateSettingsScrollbar, 80);
  });
}
const apiKeyInput = ref<string>(store.customApiKey || '');
const newKeyEmail = ref<string>('support@betscout.app');
const newKeyTier = ref<string>('enterprise');
const newKeyLabel = ref<string>('');
const newlyIssuedPlainKey = ref<string>('');

async function handleIssueAdminKey() {
  if (!newKeyEmail.value.trim()) {
    store.showToast('Enter an owner email address to issue an API key.');
    return;
  }
  const plain = await store.createAdminApiKey({
    email: newKeyEmail.value.trim(),
    tier: newKeyTier.value,
    label: newKeyLabel.value.trim(),
  });
  if (plain) {
    newlyIssuedPlainKey.value = plain;
  }
}

function copyPlainKey(val: string) {
  navigator.clipboard?.writeText(val);
  store.showToast('Copied API Key to clipboard!');
}

function copyRemoteMcpConfig() {
  const token = apiKeyInput.value.trim() || store.customApiKey || 'bs_live_YOUR_API_KEY';
  const snippet = JSON.stringify(
    {
      mcpServers: {
        betscout: {
          type: 'http',
          url: 'https://betscout.app/mcp',
          headers: {
            'X-API-Key': token,
          },
        },
      },
    },
    null,
    2,
  );
  navigator.clipboard?.writeText(snippet);
  store.showToast('Copied Remote MCP (.mcp.json) configuration to clipboard!');
}

onMounted(async () => {
  if (typeof window === 'undefined') return;
  const params = new URLSearchParams(window.location.search || '');
  const sid = params.get('session_id');
  if (sid && sid.startsWith('cs_')) {
    try {
      const resp = await fetch(`/api/billing/verify-session?session_id=${encodeURIComponent(sid)}`);
      const data = await resp.json();
      if (data?.ok) {
        if (data.api_key) {
          apiKeyInput.value = data.api_key;
          newlyIssuedPlainKey.value = data.api_key;
          store.setCustomApiKey(data.api_key);
          settingsModalOpen.value = true;
          store.showToast(`Stripe Checkout complete! Provisioned ${data.plan_tier} API & MCP Key for ${data.email}.`);
        } else {
          store.showToast(`Stripe Checkout complete! Activated ${data.plan_tier} membership for ${data.email}.`);
        }
        await store.fetchSnapshot();
      }
    } catch (_) {}
  }
});

const sportToggleItems: Record<string, string> = {
  soccer: 'Football',
  tennis: 'Tennis',
  basketball: 'Basketball',
  hockey: 'Hockey',
  football: 'NFL',
  baseball: 'Baseball',
  volleyball: 'Volleyball',
  handball: 'Handball',
  darts: 'Darts',
  table_tennis: 'Table Tennis',
  curling: 'Curling',
  mma: 'MMA',
  snooker: 'Snooker',
};

const settledCount = computed(() => Number(store.paperLedger?.settled_count || 0));
const settledWins = computed(() => Number(store.paperLedger?.settled_wins || 0));
const settledLosses = computed(() => Number(store.paperLedger?.settled_losses || 0));
const winRatePct = computed(() => (settledWins.value / Math.max(1, settledCount.value)) * 100);
const profitU = computed(() => Number(store.paperLedger?.settled_profit_u ?? 0));
const roiPct = computed(() => Number(store.paperLedger?.settled_roi_best ?? 0) * 100);
const meanClv = computed(() => Number(store.paperLedger?.mean_clv_pct ?? 0) * 100);

const workspaceTabs = computed(() => [
  {
    id: 'picks' as const,
    icon: 'fa6-solid:bolt',
    iconColor: 'text-emerald-400',
    label: 'Picks & Live In-Play',
    badge: `${store.visibleBestBets.length}`,
    badgeClass: 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50',
  },
  {
    id: 'studio' as const,
    icon: 'fa6-solid:calculator',
    iconColor: 'text-sky-400',
    label: 'Bet Slip, Dutching & Combos',
    badge: `${store.recommendedDoubles.length} Combos · ${store.mispricedBets.length} Edge`,
    badgeClass: 'bg-sky-500/20 text-sky-300 border-sky-400/50',
  },
  {
    id: 'ledger' as const,
    icon: 'fa6-solid:chart-line',
    iconColor: 'text-amber-400',
    label: 'Paper-Bet Ledger & ROI',
    badge: `${settledWins.value}W–${settledLosses.value}L (${profitU.value >= 0 ? '+' : ''}${profitU.value.toFixed(1)}u)`,
    badgeClass: 'bg-amber-500/20 text-amber-300 border-amber-400/50',
  },
  {
    id: 'audit' as const,
    icon: 'fa6-solid:microscope',
    iconColor: 'text-violet-400',
    label: 'Model Audit & Backtest',
    badge: 'Backtest',
    badgeClass: 'bg-violet-500/20 text-violet-300 border-violet-400/50',
  },
  ...(store.isAdmin
    ? [{
        id: 'intel' as const,
        icon: 'fa6-solid:microscope',
        iconColor: 'text-rose-400',
        label: 'Model Intelligence',
        badge: 'Admin',
        badgeClass: 'bg-rose-500/20 text-rose-300 border-rose-400/50',
      }]
    : []),
]);

// Smart Bet Slip calculations
const slipPool = computed(() => {
  const unlocked = store.visibleBestBets.filter((b) => !String(b.match || '').includes('🔒'));
  if (store.customSelectedMatches.size > 0) {
    const custom = unlocked.filter((b) => store.isCustomBetSelected(b));
    if (custom.length) return custom;
  }
  return unlocked;
});

const slipComboLegs = computed(() => slipPool.value.slice(0, 2));
const slipComboOdds = computed(() =>
  slipComboLegs.value.reduce((acc, l) => acc * Number(l.odds || 1), 1.0),
);
const slipComboProb = computed(() =>
  slipComboLegs.value.reduce((acc, l) => acc * Number(l.win_prob || 0.7), 1.0),
);

const slipSinglesAlloc = computed(() => {
  const top = slipPool.value.slice(0, 4);
  if (!top.length) return [];
  const weights = top.map((it) => Math.max(0.05, Number(it.win_prob || 0.7) * Number(it.odds || 1.3) - 0.9));
  const wSum = weights.reduce((a, b) => a + b, 0) || 1;
  return top.map((item, idx) => {
    const stake = betBudget.value * (weights[idx] / wSum);
    return {
      item,
      stake,
      ret: stake * item.odds,
    };
  });
});

const slipSinglesTotalReturn = computed(() =>
  slipSinglesAlloc.value.reduce((acc, s) => acc + s.ret, 0),
);

const slipHybridMaxReturn = computed(() => {
  const s1 = betBudget.value * 0.325 * (slipComboLegs.value[0]?.odds || 1);
  const s2 = betBudget.value * 0.325 * (slipComboLegs.value[1]?.odds || 1);
  const cb = betBudget.value * 0.35 * slipComboOdds.value;
  return s1 + s2 + cb;
});

// Dutching calculations
const dutchEligibleMatches = computed(() =>
  store.visibleBestBets.filter((b) => b.score_cluster_items && b.score_cluster_items.length >= 2),
);

watch(
  dutchEligibleMatches,
  (list) => {
    if (list.length && !list.some((x) => x.match === selectedDutchMatch.value)) {
      selectedDutchMatch.value = list[0].match;
    }
  },
  { immediate: true },
);

const currentDutchMatchObj = computed(() =>
  dutchEligibleMatches.value.find((m) => m.match === selectedDutchMatch.value) || dutchEligibleMatches.value[0] || null,
);

const dutchSplit2 = computed(() => {
  const items = (currentDutchMatchObj.value?.score_cluster_items || []).slice(0, 2).map((x) => ({
    label: x.label,
    prob: x.prob,
    odds: Number(x.book_odds || x.fair_odds || 6.0),
  }));
  return computeEqualPayoutDutchSplit(items, dutchStake.value);
});

const dutchSplit3 = computed(() => {
  const items = (currentDutchMatchObj.value?.score_cluster_items || []).slice(0, 3).map((x) => ({
    label: x.label,
    prob: x.prob,
    odds: Number(x.book_odds || x.fair_odds || 6.5),
  }));
  return computeEqualPayoutDutchSplit(items, dutchStake.value);
});

function selectMatchForDutching(matchName: string) {
  selectedDutchMatch.value = matchName;
  activeTab.value = 'studio';
}

async function onTrackLiveQuick() {
  if (!trackQuickInput.value.trim()) return;
  const q = trackQuickInput.value;
  trackQuickInput.value = '';
  await store.trackLiveMatchup(q);
}

async function openMatchupModal(home: string, away: string, league = '') {
  inspectorTitle.value = `${home} vs ${away}`;
  inspectorScrollShow.value = false;
  inspectorModalOpen.value = true;
  if (String(home).includes('🔒') || String(away).includes('🔒')) {
    inspectorLockedPro.value = true;
    inspectorLoading.value = false;
    return;
  }
  inspectorLockedPro.value = false;
  inspectorLoading.value = true;
  try {
    const qs = new URLSearchParams({ home, away, league });
    const r = await fetch(`/api/matchup?${qs.toString()}`, { headers: store.getAuthHeaders(false) });
    if (r.ok) {
      inspectorData.value = await r.json();
    }
  } catch (_) {
    inspectorData.value = null;
  } finally {
    inspectorLoading.value = false;
    await nextTick();
    updateInspectorScrollbar();
    setTimeout(updateInspectorScrollbar, 80);
  }
}

function openAnalyzerModal(mode: 'matchup' | 'entity' = 'matchup', initialQuery = '') {
  analyzerMode.value = mode;
  analyzerScrollShow.value = false;
  analyzerModalOpen.value = true;
  if (initialQuery) {
    analyzerQuery.value = initialQuery;
    void runLiveAnalyzer(mode);
  } else {
    void nextTick(() => {
      updateAnalyzerScrollbar();
      setTimeout(updateAnalyzerScrollbar, 80);
    });
  }
}

function switchAnalyzerMode(mode: 'matchup' | 'entity') {
  analyzerMode.value = mode;
  analyzerResult.value = null;
  analyzerScrollShow.value = false;
}

function runQuickAnalyzerSample(sampleQuery: string, mode: 'matchup' | 'entity') {
  analyzerMode.value = mode;
  analyzerQuery.value = sampleQuery;
  void runLiveAnalyzer(mode);
}

async function runLiveAnalyzer(explicitMode?: 'matchup' | 'entity') {
  const q = analyzerQuery.value.trim();
  if (!q) return;
  const hasVs = q.toLowerCase().includes(' vs ') || (q.includes(' - ') && q.split(' - ').length === 2);
  const effectiveMode = explicitMode || (hasVs ? 'matchup' : analyzerMode.value);
  analyzerMode.value = effectiveMode;
  analyzerLoading.value = true;
  analyzerScrollShow.value = false;
  try {
    const qs = new URLSearchParams({ q, mode: effectiveMode });
    const endpoint = effectiveMode === 'entity' && !hasVs ? '/api/analyze-entity' : '/api/analyze-live';
    const r = await fetch(`${endpoint}?${qs.toString()}`, { headers: store.getAuthHeaders(false) });
    analyzerResult.value = await r.json();
    if (analyzerResult.value?.mode === 'entity') {
      analyzerMode.value = 'entity';
    } else if (analyzerResult.value?.mode === 'matchup') {
      analyzerMode.value = 'matchup';
    }
  } catch (_) {
    analyzerResult.value = null;
  } finally {
    analyzerLoading.value = false;
    await nextTick();
    updateAnalyzerScrollbar();
    setTimeout(updateAnalyzerScrollbar, 80);
  }
}

async function openShareSinglePickModal(b: BestBetItem) {
  const meta: PickCardMeta = {
    sport_cat: b.sport_cat,
    comp: b.competition || b.sport_league,
    match: b.match,
    pick: b.pick_name || b.pick,
    odds_display: b.odds_display,
    win_prob_str: `${(Number(b.win_prob || 0.75) * 100).toFixed(1)}%`,
    fair_str: `@ ${Number(b.min_fair_odds || 1.33).toFixed(2)}`,
    exact_score: b.exact_score_pick || 'Moneyline Edge',
    announced_at_local: b.announced_at_local || store.generatedAtLocal,
    date_local: b.date_local || b.date,
    tier: b.tier,
    badge: String(b.tier || 'HIGH-CONVICTION').toUpperCase(),
  };
  currentShareCardMeta.value = meta;
  const ico = getSportEmoji(b.sport_cat);
  shareMessageText.value = [
    '🎯 **BETSCOUT — HIGH-CONVICTION PICK**',
    '',
    `${ico} **${b.match}**`,
    `🕒 Match Start: \`${b.date_local || b.date}\``,
    `👉 Pick: **${b.pick_name || b.pick}**`,
    `💰 Odds: **${b.odds_display}**${b.exact_score_pick ? ` · 🎲 Score Proj: **${b.exact_score_pick}**` : ''}`,
    '',
    '⚡ *BetScout · Sports Edge & Score Intelligence*',
  ].join('\n');
  shareModalOpen.value = true;
  await nextTick();
  renderCanvasPickCard(pickCardCanvasRef.value, meta);
}

async function openShareBoosterModal(combo: BankerBoosterCombo) {
  const meta: PickCardMeta = {
    sport_cat: combo.legs[0]?.sport_cat || 'all',
    comp: 'BANKER PROFITABILITY BOOSTER',
    match: combo.title,
    pick: `${combo.legs.map((l) => l.pick_name || l.pick).join(' + ')}`,
    odds_display: `${combo.combinedOdds.toFixed(2)}x (+${combo.netYieldPct}% Profit)`,
    win_prob_str: `${(combo.combinedProb * 100).toFixed(1)}%`,
    fair_str: `@ ${combo.fairOdds.toFixed(2)}`,
    exact_score: `${combo.legs.length}-Leg Banker Multiplier`,
    date_local: combo.legs[0]?.date_local || 'Today',
    tier: 'BANKER BOOSTER',
    badge: `+${combo.netYieldPct}% PROFIT BOOST`,
  };
  currentShareCardMeta.value = meta;
  shareMessageText.value = [
    `🚀 **BETSCOUT — ${combo.title.toUpperCase()}**`,
    `💰 *Combined Odds: ${combo.combinedOdds.toFixed(2)}x (+${combo.netYieldPct}% Profit) · Hit Prob: ${(combo.combinedProb * 100).toFixed(1)}%*`,
    '',
    ...combo.legs.map(
      (l, i) =>
        `${i + 1}. ${getSportEmoji(l.sport_cat)} **${l.pick_name || l.pick}** (${l.match}) @ **${l.odds.toFixed(2)}**`,
    ),
    '',
    '⚡ *BetScout · Sports Edge & Score Intelligence*',
  ].join('\n');
  shareModalOpen.value = true;
  await nextTick();
  renderCanvasPickCard(pickCardCanvasRef.value, meta);
}

async function openShareSlateModal() {
  const items = store.visibleBestBets.slice(0, 12);
  const top = items[0];
  const meta: PickCardMeta = {
    sport_cat: top?.sport_cat || 'soccer',
    comp: 'DAILY HIGH-CONVICTION SLATE',
    match: top ? `${top.match}${items.length > 1 ? ` (+${items.length - 1} More)` : ''}` : 'Daily Slate',
    pick: top ? top.pick_name || top.pick : `${items.length} Qualifying Picks`,
    odds_display: top?.odds_display || '—',
    win_prob_str: top ? `${(top.win_prob * 100).toFixed(1)}%` : `${items.length} Picks`,
    fair_str: top ? `@ ${top.min_fair_odds.toFixed(2)}` : 'Calibrated',
    exact_score: top?.exact_score_pick || 'Multi-Sport Slate',
    date_local: top?.date_local || 'Today',
    badge: `${items.length} ACTIVE PICKS`,
  };
  currentShareCardMeta.value = meta;
  shareMessageText.value = [
    '⚡ **BETSCOUT — DAILY PICKS & UPDATES**',
    '',
    ...items.map(
      (it, idx) =>
        `${idx + 1}. ${getSportEmoji(it.sport_cat)} **${it.match}**\n   🕒 \`${it.date_local}\` · 🎯 Pick: **${it.pick_name || it.pick}** · 💰 **${it.odds_display}**`,
    ),
    '',
    '⚡ *BetScout · Sports Edge & Score Intelligence*',
  ].join('\n');
  shareModalOpen.value = true;
  await nextTick();
  renderCanvasPickCard(pickCardCanvasRef.value, meta);
}

function downloadCanvasPng() {
  const cv = pickCardCanvasRef.value;
  if (!cv) return;
  const a = document.createElement('a');
  const slug = String(currentShareCardMeta.value?.match || 'betscout_pick')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_|_$/g, '');
  a.download = `${slug}.png`;
  a.href = cv.toDataURL('image/png');
  a.click();
}

function copyShareMessage() {
  navigator.clipboard?.writeText(shareMessageText.value);
  store.showToast('Copied formatted message to clipboard!');
}

async function postShareToDiscord() {
  try {
    const resp = await fetch('/api/discord', {
      method: 'POST',
      headers: store.getAuthHeaders(),
      body: JSON.stringify({
        text: shareMessageText.value,
        sport: store.sportFilter,
        pick_card: currentShareCardMeta.value,
        include_image: true,
      }),
    });
    const d = await resp.json();
    if (d.ok) {
      store.showToast('Posted pick & Notification Card to Discord!');
      shareModalOpen.value = false;
    } else {
      store.showToast(`Discord error: ${d.error || 'Failed'}`);
    }
  } catch (err) {
    store.showToast(`Network error: ${err}`);
  }
}
</script>
