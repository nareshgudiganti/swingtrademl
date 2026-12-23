# TradeMind DevCenter (Cloudflare Pages)

`site/` holds the files of the read-only DevCenter at https://trademind-devcenter.pages.dev/.
The site has no build step: it is plain HTML, CSS and JavaScript. Publishing is the owner's job.
Merging a change here does **not** update the live site.

| File | What it does |
|---|---|
| `index.html`, `style.css`, `refinement.css`, `intelligence.css` | Page shell and styles |
| `app.js`, `intelligence.js`, `baseline.json` | **V1** views. They read `docs/ai/v1-tracker/` from GitHub when "Refresh GitHub" is pressed, with `baseline.json` as the pinned fallback |
| `v2.js` | **V2** tab and the "TradeMind V2" entry in the version selector. It reads `docs/ai/v2-tracker/tracker.json` from GitHub `main` (V2-M00-T05) |

V2 is deliberately **not** listed in `docs/ai/devcenter/versions.json`. `app.js` checks every listed version against
the V1 data shape, and the V2 tracker has a different shape, so listing it would make the whole V1 refresh fail.

## Deploy (owner only)

1. Cloudflare dashboard → Workers & Pages → the `trademind-devcenter` project → **Create deployment**.
2. Upload the **contents** of `devcenter/site/` (not the `devcenter` folder itself), from the merged `main`.
3. After it finishes, open https://trademind-devcenter.pages.dev/#v2 and check: the source card shows `main` and a
   commit; the task count matches `tracker.json`; the version selector switches between V1 and V2.

Alternative with the Wrangler CLI (needs the owner's Cloudflare login):
`npx wrangler pages deploy devcenter/site --project-name trademind-devcenter`

Rollback: in the Pages project, open **Deployments**, pick the previous deployment and choose **Rollback**.
