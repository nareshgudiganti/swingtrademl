"""Application settings, loaded once from the environment at import time.

Everything the app can be tuned with lives here. Nothing reads `os.environ`
directly anywhere else — that keeps the deployment surface to a single file and
makes the move to a cloud secret manager a config change rather than a code
change.
"""

from __future__ import annotations

import warnings
from datetime import date, time
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# repo root — backend/src/swing_trade_ml/core/config.py -> up 4 levels
REPO_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", REPO_ROOT / "backend" / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---------------------------------------------------------------- core --
    APP_NAME: str = "Swing Trade ML"
    ENVIRONMENT: Literal["local", "staging", "production"] = "local"
    DEBUG: bool = True
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: Literal["json", "console"] = "console"
    # Count ERROR log lines by kind in Redis for the daily check's "new kind of error" (qa9).
    ERROR_WATCH_ENABLED: bool = True
    TIMEZONE: str = "Asia/Kolkata"

    # ----------------------------------------------------------------- api --
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000
    API_V1_PREFIX: str = "/api/v1"
    CORS_ORIGINS: str = "http://localhost:5173"

    # Who may see and trade the real Zerodha account (My Holdings): signed-in
    # owner accounts whose username is listed here, comma separated, plus the
    # shared API key (the owner's own scripts). Nobody else: real money is personal.
    REAL_ACCOUNT_USERS: str = "sudeeksha"

    API_KEY: str = "change-me"
    # The shared X-API-Key still works while this is true. Turn it off (false) once every script
    # uses its own scoped key (POST /admin/service-keys); then the shared key is refused outright.
    LEGACY_API_KEY_ENABLED: bool = True
    # Privileged legacy admin routes (plan changes, grants, invite decisions, service keys, reset emails)
    # also need the admin two-step code. OFF until the owner has set up two-step sign-in.
    ADMIN_MFA_ENFORCED: bool = False
    JWT_SECRET_KEY: str = "change-me"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 720

    # Self-registration. Off by default; invitations replace it (release C). Turn on in .env only for local development.
    ALLOW_SIGNUP: bool = False

    # Release switches (core/release_switches.py). Both OFF: they only gate NEW surfaces.
    # Customer screens visible to non-owner customers.
    ALLOW_CUSTOMER_SCREENS: bool = False
    # The owner's explainer, POST /assistant/ask (TM-062): fixed-template answers, no AI provider.
    ALLOW_ASSISTANT: bool = False
    # A trained model may be promoted to live use.
    ALLOW_MODEL_PROMOTION: bool = False

    # Email (Resend). "log" = nothing leaves the machine (dev/test); "resend" = real email.
    # Verification is only enforced at sign-in when REQUIRE_EMAIL_VERIFICATION is on (off: every
    # existing member signs in as before). See docs/EMAIL-SETUP.md.
    EMAIL_PROVIDER: str = "log"
    RESEND_API_KEY: str = ""
    EMAIL_FROM: str = ""
    APP_BASE_URL: str = ""
    REQUIRE_EMAIL_VERIFICATION: bool = False

    # Google "Sign in with Google" — from console.cloud.google.com, an OAuth
    # 2.0 Client ID (type: Web application) with this exact redirect URI added.
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URL: str = "http://localhost:8000/api/v1/auth/google/callback"
    # Where the browser lands after a successful Google login, with the JWT
    # appended as a query param for the SPA to pick up.
    FRONTEND_URL: str = "http://localhost:5173"
    # Comma-separated allow-list. Deliberately required (not "empty means
    # allow everyone") — this is a personal trading tool, not a public SaaS,
    # and Google login must never become "any Google account gets a trading
    # bot" just because the button exists.
    GOOGLE_ALLOWED_EMAILS: str = ""

    # ------------------------------------------------------------ database --
    DATABASE_URL: str = (
        "postgresql+psycopg://swingtrade:swingtrade_local_pw@localhost:5432/swing_trade_ml"
    )
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_ECHO: bool = False
    DB_AUTO_MIGRATE: bool = True

    REDIS_URL: str = "redis://localhost:6379/0"

    # Per-IP request limits (api/rate_limit.py, tracker qa7). Fixed one-minute
    # windows counted in Redis. If Redis is unreachable requests are allowed
    # (fail open), so this can never lock the owner out of signing in.
    RATE_LIMIT_ENABLED: bool = True
    # Sign-in endpoints (password, Google, Kite login/callback, sign-up,
    # password change) share one counter per IP.
    RATE_LIMIT_AUTH_PER_MINUTE: int = 10
    # No-login endpoints (/auth/options, "/"). /health and /ready are left
    # unlimited: uptime and the after-deploy check call them.
    RATE_LIMIT_PUBLIC_PER_MINUTE: int = 60
    # Peers whose X-Forwarded-For / X-Real-IP headers are believed: our own
    # nginx and Docker's bridge gateway. Anyone else's headers are ignored.
    RATE_LIMIT_TRUSTED_PROXIES: str = "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"

    # ------------------------------------------------------- trading mode --
    TRADING_MODE: Literal["paper", "live"] = "paper"
    ALLOW_LIVE_TRADING: bool = False
    # Real orders the OWNER places by hand from My Holdings, while the bot
    # itself stays on paper. A third, separate latch: it never opens the bot's
    # path (get_broker() still reads only the two above), and KiteBroker only
    # honours it for requests carrying the reserved My Holdings order tag
    # (brokers/base.py). Off unless the owner turns it on in prod.
    ALLOW_REAL_HOLDINGS_ORDERS: bool = False
    # Hard money limits on those buys (sells are never blocked by money).
    REAL_HOLDINGS_MAX_ORDER_INR: float = 10_000.0
    REAL_HOLDINGS_MAX_DAY_INR: float = 25_000.0

    PAPER_STARTING_CAPITAL: float = 1_000_000.0
    # Manual paper-testing book (separate positions from the bot portfolio).
    PAPER_TESTER_ENABLED: bool = False
    PAPER_TESTER_STARTING_CAPITAL: float = 1_000_000.0
    # The date the current clean paper trial opened. Performance figures are
    # measured from here, so the headline P&L answers "is the bot working
    # now" rather than averaging in a system that has since been replaced.
    #
    # The 70 trades before 28 Sep 2026 were booked by a scan whose sizing and
    # slot allocation were both broken (78fe87b) and whose entry rules changed
    # mid-run. Their -2% is a fact about code that no longer exists, so it
    # would only mislead. Nothing is deleted — `?since=all` still returns the
    # whole record.
    #
    # Deliberately a code default, not just an env var: production's .env is
    # not reachable from here, and a trial boundary is a fact about the
    # project worth reading in the repo. An env var of the same name still
    # overrides it, and setting it empty disables the windowing entirely.
    PAPER_TRIAL_START_DATE: date | None = date(2026, 9, 28)
    PAPER_SLIPPAGE_BPS: float = 5.0
    # Zerodha charges ZERO brokerage on equity delivery (CNC), which is the
    # only product this app trades — the widely-quoted flat 20 is the
    # intraday/F&O rate. Modelling it here overstated the cost of every
    # simulated round trip, most severely at small position sizes.
    PAPER_BROKERAGE_PER_ORDER: float = 0.0
    # Statutory charges are NOT symmetric between legs: stamp duty is levied
    # on the buy only. One blended rate therefore overstates the sell and
    # understates the buy.
    #   Buy : STT 10 + exchange 0.297 + SEBI 0.01 + stamp 1.5 + GST 0.055
    #   Sell: STT 10 + exchange 0.297 + SEBI 0.01             + GST 0.055
    PAPER_TAX_BPS_BUY: float = 11.9
    PAPER_TAX_BPS_SELL: float = 10.4
    # Zerodha's DP (Depository Participant) charge: a flat per-scrip fee on
    # every DELIVERY SELL, charged by the depository (CDSL/NSDL) + Zerodha,
    # regardless of quantity or value. Never on buys, never on intraday (MIS)
    # — only CNC sells, which is exactly what every exit in this app is. This
    # was previously missing from the paper cost model entirely, silently
    # understating real charges on every single trade.
    # 13.50 + 18% GST. Flat, so it is 0.80% of a 2,000 position and 0.008%
    # of a 200,000 one — the single reason a small account must hold few
    # large positions rather than many small ones, and why scaling out of a
    # small position costs a second full fee.
    PAPER_DP_CHARGE_PER_SELL: float = 15.93

    # ------------------------------------------------------------ zerodha --
    KITE_API_KEY: str = ""
    KITE_API_SECRET: str = ""
    # Since 1 Apr 2026 Zerodha rejects any API MARKET / SL-M order without a
    # non-zero market protection: -1 lets Zerodha choose, 1-100 is a percentage.
    KITE_MARKET_PROTECTION: float = -1.0
    # There is deliberately no KITE_REDIRECT_URL here. Where Zerodha sends the
    # browser after login is registered on the Kite app itself
    # (developers.kite.trade > your app > Redirect URL) and nothing this app
    # sends can override it — kiteconnect's login_url() carries only the API
    # key. A setting did exist here and was read by nothing, which cost a day
    # of debugging: the app was still registered against the localhost default
    # while prod ran at swingtrademl.com, so every login dropped its token on
    # a dead laptop URL and /kite/session just reported no session, with no
    # error anywhere. If logins "do nothing", check the console, not the env.

    # Optional: credentials for the unattended daily login (see
    # brokers/kite.py's auto_login). Kite access tokens expire ~06:00 IST
    # every day regardless of trading mode, so without this someone has to
    # remember to click "Log in to Kite" every single trading morning. Blank
    # KITE_TOTP_SECRET disables the feature — the scheduled job just skips
    # itself and the manual login flow keeps working as the fallback.
    KITE_USER_ID: str = ""
    KITE_PASSWORD: str = ""
    KITE_TOTP_SECRET: str = ""

    # Groww holdings sync (read-only: token + holdings, nothing else). Blank
    # disables the feature. GROWW_TOTP_TOKEN is the TOTP API key from the Groww
    # cloud API page; GROWW_TOTP_SECRET is its base32 secret, not a 6-digit code.
    GROWW_TOTP_TOKEN: str = ""
    GROWW_TOTP_SECRET: str = ""

    # -------------------------------------------------------- market data --
    DEFAULT_WATCHLIST: str = "RELIANCE,TCS,INFY,HDFCBANK,ICICIBANK"
    HISTORICAL_BACKFILL_DAYS: int = 1825
    # Market-context benchmark for relative-strength/regime features. Kite's
    # own tradingsymbol for the index — confirmed live against the instrument
    # dump (segment="INDICES", instrument_type is unhelpfully "EQ" like every
    # equity, so this is matched by exact tradingsymbol, not type/segment).
    BENCHMARK_INDEX_SYMBOL: str = "NIFTY 50"
    LIVE_CANDLE_INTERVAL: str = "15minute"
    LIVE_POLL_SECONDS: int = 60
    MARKET_OPEN_TIME: str = "09:15"
    MARKET_CLOSE_TIME: str = "15:30"

    # ----------------------------------------------------------- strategy --
    SIGNAL_SCAN_CRON_HOUR: int = 15
    SIGNAL_SCAN_CRON_MINUTE: int = 45
    # #316: while the session's candles are missing, the scan re-checks every few minutes until this
    # IST time on the same day, then gives up with one alert. Later recovery slots are an owner decision.
    SCAN_RETRY_EVERY_MINUTES: int = 5
    SCAN_RETRY_DEADLINE_HOUR: int = 17
    SCAN_RETRY_DEADLINE_MINUTE: int = 0
    # #357: during that retry window, also re-download the stocks today's price report lists as missing.
    # Off until the owner decides: the new prices can let a scan that is waiting for them (and its paper
    # trades) run later the same day. The report, its reasons, the one alert and Admin > Jobs work either way.
    INGEST_RETRY_DOWNLOAD_ENABLED: bool = False
    ENABLE_SCHEDULER: bool = True
    # The TradeMind brain (brain/ package) runs beside version 1 and only
    # records decisions. Off by default so production is unchanged until the
    # owner turns it on; set BRAIN_ENABLED=true locally to schedule its runs.
    BRAIN_ENABLED: bool = False
    # Customer account deletion (request, confirm by email, grace period, anonymise). OFF by default: while
    # off, request/confirm answer 404 and the daily job does nothing. Cancelling a scheduled deletion always works.
    ACCOUNT_DELETION_ENABLED: bool = False
    ACCOUNT_DELETION_GRACE_DAYS: int = 14
    # Pro subscription billing (sandbox only for now). BILLING_ENABLED is the master switch for the
    # billing ROUTES (off = 404). It never affects plan resolution: existing grants and entitled
    # subscriptions are always honoured. BILLING_ACCEPT_NEW_CHECKOUTS only gates POST /billing/checkout.
    BILLING_ENABLED: bool = False
    BILLING_ACCEPT_NEW_CHECKOUTS: bool = False
    # HARD GUARD: with this False any Razorpay key id not starting with rzp_test_ is refused.
    # Nothing sets it True; live billing stays off through 2026.
    ALLOW_LIVE_BILLING: bool = False
    BILLING_PROVIDER: str = "fake"  # "fake" (no network) | "razorpay"
    RAZORPAY_KEY_ID: str = ""
    RAZORPAY_KEY_SECRET: str = ""
    RAZORPAY_WEBHOOK_SECRET: str = ""
    RAZORPAY_PLAN_ID_PRO_MONTHLY: str = ""
    # PLACEHOLDER price in paise (49900 = Rs 499). The owner sets the real price.
    PRO_PRICE_MONTHLY_PAISE: int = 49900
    # Days Pro continues past the paid-through date while a renewal is retried (Razorpay: ~3-4 days).
    BILLING_GRACE_DAYS: int = 4
    # Daily shadow-testing lanes (10-day, 15-day). Off by default; the job is not wired into the scheduler yet.
    LANE_SHADOW_ENABLED: bool = False
    # Owner-chosen model per lane slot, JSON like {"10d-large": 123}. Never auto-picked.
    LANE_SHADOW_MODELS: str = ""
    # Telegram alerts after live brain runs (market mode changed, new TRADE ideas,
    # holdings needing attention). Off by default; needs BRAIN_ENABLED too.
    BRAIN_ALERTS_ENABLED: bool = False
    # Optional M08 gates (Phase 3 playbook / sector experiments). Off by default.
    BRAIN_SECTOR_GATE_TOP_N: int = 0  # 0 = off; e.g. 5 = only top 5 sectors by M11 rank
    BRAIN_PLAYBOOK_GATE: bool = False  # require M12-style setup when on
    # #261 S3: store each decision's check evidence and model identity (brain/evidence.py). Off by default;
    # the owner switches it on after the migration has run. An audit record only: never changes a decision.
    BRAIN_DECISION_EVIDENCE: bool = False
    # #697 L1: also judge 5-, 10- and 15-session evidence separately and record it (brain_horizon_decisions).
    # The existing decisions do not change. Off by default. Also builds and reads each horizon's own
    # similar-case memory (brain_horizon_experience, #697 L4).
    BRAIN_MULTI_HORIZON: bool = False
    # ps7: rules that put the brain back into practice by themselves once it is in the approval or
    # automatic stage (services/brain_golive/pause_rules.py). 0 = off; the owner sets the numbers.
    BRAIN_PAUSE_LOSING_STREAK: int = 0
    BRAIN_PAUSE_BEHIND_AFTER_IDEAS: int = 0
    BRAIN_PAUSE_FAILED_NIGHTLY_RUNS: int = 0

    # --------------------------------------------------------------- risk --
    # MAX_POSITION_PCT and MAX_OPEN_POSITIONS are no longer read by the entry
    # path, the scan or the backtest: both now scale with account size (see
    # services/limits.py). Kept so an existing .env that sets them still
    # loads; changing them has no effect.
    MAX_POSITION_PCT: float = 0.10
    MAX_OPEN_POSITIONS: int = 10
    RISK_PER_TRADE_PCT: float = 0.01
    # "risk_based" (default) sizes off distance-to-stop — see
    # calculate_quantity(). "fixed_amount" instead targets a flat rupee spend
    # per position regardless of stop distance, for a deliberately small,
    # capital-light live rollout: at 1 real share per trade, Zerodha's flat
    # per-scrip DP charge on every sell (~₹18-24) plus this app's own
    # per-order cost model dominates a small stock's entire position value,
    # so results would measure fee drag, not the strategy. A small fixed
    # amount (₹5,000-10,000+) keeps costs a sane fraction of position size.
    POSITION_SIZING_MODE: Literal["risk_based", "fixed_amount"] = "risk_based"
    FIXED_POSITION_AMOUNT_INR: float = 10_000.0
    DEFAULT_STOP_LOSS_PCT: float = 0.05
    DEFAULT_TAKE_PROFIT_PCT: float = 0.15
    # Owner decision (Sept 2026): halt new entries at 15% below peak
    # (−₹1,50,000 at ₹10 lakh). Never force-sells.
    MAX_PORTFOLIO_DRAWDOWN_PCT: float = 0.15
    # Testing mode (owner, 2026-10-28): while the brain is in practice, its idea words ignore the
    # account's money limits so the model score alone decides. Off by default; never in live mode.
    # services/testing_mode.py.
    TESTING_NO_LIMITS: bool = False
    # Blocks re-entering a symbol for this many days after it stopped this
    # same strategy out — added after the small-cap backtest showed the same
    # name (LATENTVIEW) getting stopped out three separate times in a few
    # months, re-bought each time the moment confidence cleared the bar
    # again with no memory of just having lost money on it.
    STOP_LOSS_COOLDOWN_DAYS: int = 5
    # A held position's model confidence has to fall this many percentage
    # points below what it was at entry, AND into the "weakening" zone
    # (below the midpoint of ML_MIN_CONFIDENCE and the strategy's own
    # exit_confidence), before a decay alert fires. Two conditions, not one:
    # a single day's normal probability jitter (e.g. 66% -> 63%) must never
    # trigger this — only a real decline into genuinely weaker territory.
    CONFIDENCE_DECAY_ALERT_PCT: float = 0.15
    # Partial profit booking (selling part of a position at a first target,
    # opted into per strategy via Strategy.params["scale_out_at_pct"]) is
    # skipped for any position worth less than this. The reason is the flat
    # depository fee (PAPER_DP_CHARGE_PER_SELL): every sell pays it in full
    # regardless of size, so splitting one exit into two doubles it. On a
    # small position that second fee eats the profit the early sale was meant
    # to lock in; around here it falls to roughly 0.1% of the position and
    # stops mattering.
    SCALE_OUT_MIN_POSITION_INR: float = 16_000.0

    # ----------------------------------------------------------------- ml --
    MODEL_ARTIFACT_DIR: str = "./data/models"
    # The ops digest flags the server disk once it is this percent full (or more).
    OPS_DISK_WARN_PCT: int = Field(85, ge=1, le=100)
    # D27: the server's backup folder, mounted read-only into the app (docker-compose.prod.yml). When set,
    # the ops digest and a daily job read daily-last.txt and offsite-last-ok.txt there; a record older than
    # the limit means the nightly backup did not run (or the off-server copy is overdue). Unset = not judged.
    BACKUP_STATUS_DIR: str | None = None
    BACKUP_OVERDUE_HOURS: int = Field(26, ge=1, le=240)
    # Where a second copy of every trained artifact is kept. Disabled until
    # set, because only the operator knows which path is actually off-server
    # - a mounted volume, a synced folder, an object-storage mount. Three
    # model files were lost once with nothing to restore them from.
    MODEL_BACKUP_DIR: str | None = None
    # Where the weekly prediction-reliability report (Sunday job) saves its dated files.
    RELIABILITY_REPORT_DIR: str = "./data/reliability"
    # Weekly train/serve parity (#526 R1): seconds the weekly job may spend rebuilding training data before it
    # stops and says "not checked: time budget". Owner approved 300 s on 13 Dec 2026 (design section 5.2).
    # The budget is checked between models, so one model's rebuild can run past it.
    MODEL_PARITY_BUDGET_SECONDS: int = 300
    # Run health (#266). Defaults are the design's proposals; OWNER TO CONFIRM (design section 9, D-O1).
    # Minutes a daily step may run past its scheduled time before the daily check calls it late.
    RUN_HEALTH_GRACE_MINUTES: int = 30
    # The Brain run waits for the scan (a follow-up job), so it gets longer.
    RUN_HEALTH_BRAIN_GRACE_MINUTES: int = 45
    # A research or paper lane whose last run is older than this many days has stopped (weekend + holiday).
    RUN_HEALTH_LANE_MAX_AGE_DAYS: int = 4
    # Training-basis drift (#526 R2): how recent served inputs may differ from what a model's saved scaler remembers.
    # Design section 5.3 values, owner-approved 12 Dec 2026 (D-O2); revisit after about four weekly runs.
    MODEL_BASIS_SHIFT_SD: float = 1.0  # a stock-level input whose recent average moved this many scaler SDs
    MODEL_BASIS_RATIO_LOW: float = 0.5  # recent spread / training spread outside [low, high]
    MODEL_BASIS_RATIO_HIGH: float = 2.0
    MODEL_BASIS_WINDOW_DAYS: int = 20  # recent bar dates compared
    MODEL_BASIS_MIN_DAYS: int = 15  # fewer distinct dates than this: "not enough days", never fine
    # The trade the system actually takes: +8% before -4%, within 15 trading
    # days. These three move together — changing one without the others
    # recreates the mismatch this replaced, where the model scored a 5-day
    # question while the exit policy ran a 15%/60-day one.
    ML_PREDICTION_HORIZON_DAYS: int = 15
    ML_TARGET_RETURN_PCT: float = 0.08
    ML_STOP_RETURN_PCT: float = 0.04
    # Where half the position is banked on the way to the target. Deliberately
    # short of ML_TARGET_RETURN_PCT: the label only promises the target is
    # reached before the stop, not that it is held, so taking part of the move
    # off is how that promise is converted into cash.
    ML_FIRST_TARGET_PCT: float = 0.05
    # At or below this the model is actively signalling weakness, so an open
    # position is exited on the score rather than waiting for a hard level.
    ML_EXIT_CONFIDENCE: float = 0.35
    ML_TRAIN_TEST_SPLIT: float = 0.2
    # "Real question" calibrated models - OFF while the suffix is empty (nothing
    # changes). Set it to "_barrier_cal" and every ml_swing strategy is scored by
    # the model named <its model_name>_barrier_cal instead; unset it to roll back.
    # A calibrated score is a true hit rate (~15% on average, not 60-90%), so the
    # buy bar and weakness line are separate and only used while the suffix is set.
    # If the named model does not exist the strategy produces no signal at all.
    ML_REAL_QUESTION_SUFFIX: str = ""
    ML_REAL_QUESTION_MIN_CONFIDENCE: float = 0.40
    ML_REAL_QUESTION_EXIT_CONFIDENCE: float = 0.10
    ML_MIN_CONFIDENCE: float = 0.60
    ML_RANDOM_SEED: int = 42

    # ------------------------------------------------------------- finance --
    # Guard against an oversized statement upload — FastAPI does not cap
    # UploadFile size on its own.
    FINANCE_MAX_UPLOAD_MB: int = 20

    # ----------------------------------------------------------- telegram --
    TELEGRAM_ENABLED: bool = False
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_CHAT_ID: str = ""
    # Filters only the INFORMATIONAL messages (those tagged with a switchable alert kind). Safety alerts
    # (sells, stop-losses, real-money orders, risk stops, login and system problems) carry no kind and are
    # sent whatever this list says (#482); only TELEGRAM_ENABLED, the token and the chat id switch them off.
    TELEGRAM_NOTIFY_ON: str = "signal,order,fill,error,daily_summary,system"
    # Telegram messages come from production only (ENVIRONMENT=production). A laptop running
    # with the real token in its .env would otherwise send its own paper-trading messages to the
    # same chat. Set true only for a deliberate local test of the messages themselves.
    TELEGRAM_SEND_OUTSIDE_PRODUCTION: bool = False

    # ------------------------------------------------------------ derived --

    @model_validator(mode="after")
    def _production_secrets(self) -> Settings:
        """In production, refuse the placeholder API key / JWT secret and warn about short ones.

        The defaults exist so a fresh local checkout runs; on a reachable server they would let
        anyone with the repo's default sign in. Only `production` is checked, so local runs, tests
        and staging are unaffected. A short secret only warns: a hard failure there could take a
        working server down for a weak-but-private value.
        """
        if self.ENVIRONMENT != "production":
            return self
        for name in ("API_KEY", "JWT_SECRET_KEY"):
            value = getattr(self, name)
            if value == "change-me":
                raise ValueError(
                    f"{name} is still the placeholder 'change-me' while ENVIRONMENT=production. "
                    "Set a long random value in the server's .env."
                )
            if len(value) < 32:
                warnings.warn(
                    f"{name} is shorter than 32 characters in production; use a longer random value.",
                    UserWarning,
                    stacklevel=2,
                )
        return self

    @field_validator("MODEL_ARTIFACT_DIR")
    @classmethod
    def _resolve_artifact_dir(cls, v: str) -> str:
        """Make relative artifact paths absolute against the current working
        directory, not REPO_ROOT.

        REPO_ROOT is computed by walking up from this file's own location,
        which only lands on the actual repo root in the editable/src install
        layout. Inside the Docker image the package is a real wheel under
        site-packages, so that walk lands somewhere under
        /usr/local/lib/python3.x instead — not writable by the non-root
        `appuser` the container runs as, and training crashed outright the
        first time this ran against real data. cwd is correct in both cases:
        it's /app in the container (where the Dockerfile already creates and
        chowns data/models) and `backend/` for a normal local run.
        """
        p = Path(v)
        return str(p if p.is_absolute() else (Path.cwd() / p).resolve())

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def watchlist(self) -> list[str]:
        return [s.strip().upper() for s in self.DEFAULT_WATCHLIST.split(",") if s.strip()]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def telegram_events(self) -> set[str]:
        return {e.strip().lower() for e in self.TELEGRAM_NOTIFY_ON.split(",") if e.strip()}

    @computed_field  # type: ignore[prop-decorator]
    @property
    def market_open(self) -> time:
        h, m = self.MARKET_OPEN_TIME.split(":")
        return time(int(h), int(m))

    @computed_field  # type: ignore[prop-decorator]
    @property
    def market_close(self) -> time:
        h, m = self.MARKET_CLOSE_TIME.split(":")
        return time(int(h), int(m))

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_live_trading(self) -> bool:
        """Real money is only at risk when BOTH latches are open.

        Requiring two independent flags means no single careless edit — or a
        stray env var in a deploy config — can flip a paper system into a live
        one. Every order path in the codebase asks this property, never
        TRADING_MODE directly.
        """
        return self.TRADING_MODE == "live" and self.ALLOW_LIVE_TRADING

    @computed_field  # type: ignore[prop-decorator]
    @property
    def model_dir(self) -> Path:
        p = Path(self.MODEL_ARTIFACT_DIR)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @computed_field  # type: ignore[prop-decorator]
    @property
    def kite_configured(self) -> bool:
        return bool(self.KITE_API_KEY and self.KITE_API_SECRET)

    def post_login_url(self) -> str:
        """Where the browser lands after Google sign-in (no trailing slash).

        FRONTEND_URL when it was set. Left at its localhost default while the
        Google callback address is a real site, the token would be sent to
        http://localhost:5173 and the app on that site would never see it, so
        use the site that handled the callback instead.
        """
        default = "http://localhost:5173"
        explicit = self.FRONTEND_URL.rstrip("/")
        if explicit != default:
            return explicit
        callback = urlparse(self.GOOGLE_REDIRECT_URL)
        if callback.hostname not in (None, "", "localhost", "127.0.0.1"):
            return f"{callback.scheme}://{callback.netloc}"
        return default

    @computed_field  # type: ignore[prop-decorator]
    @property
    def google_allowed_emails(self) -> set[str]:
        return {e.strip().lower() for e in self.GOOGLE_ALLOWED_EMAILS.split(",") if e.strip()}

    @computed_field  # type: ignore[prop-decorator]
    @property
    def google_oauth_configured(self) -> bool:
        """Both the OAuth app credentials AND at least one allowed email must
        be set — see GOOGLE_ALLOWED_EMAILS above for why the latter is not
        optional."""
        return bool(
            self.GOOGLE_CLIENT_ID and self.GOOGLE_CLIENT_SECRET and self.google_allowed_emails
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
