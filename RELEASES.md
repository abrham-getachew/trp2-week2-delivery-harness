# Releases

| product | version | commit | time (UTC) | Sim Hours run |
|---|---|---|---|---|
| larkspur-pantry-box-desk | 1.0.0 | a9674e908d995f955639deb5ee69f235e0df2798 | 2026-12-18T11:55:12.376569Z | 01a288fd-9024-74c9-8ef9-9711015e5daf |
| larkspur-pantry-box-desk | 1.1.0 | a9674e908d995f955639deb5ee69f235e0df2798 | 2026-12-18T12:15:54.740007Z | 01a288fd-9024-74c9-8ef9-9711015e5daf |
| larkspur-pantry-box-desk | 1.0.0 | ce73031e012a29ada9661549d56fa59359537c5d | 2026-12-19T12:24:19.511502Z | 01a28e40-e3e0-74a6-a346-8ec0469179f5 |
| larkspur-pantry-box-desk | 1.1.0 | ce73031e012a29ada9661549d56fa59359537c5d | 2026-12-19T12:44:27.574882Z | 01a28e40-e3e0-74a6-a346-8ec0469179f5 |
| larkspur-pantry-box-desk | 1.0.0 | 0969f1e3f0e18f87733e8980113d4f4b8deab166 | 2026-12-19T13:18:32.821795Z | 01a28e72-b230-7758-a0a5-273132b55ca0 |
| larkspur-pantry-box-desk | 1.1.0 | 0969f1e3f0e18f87733e8980113d4f4b8deab166 | 2026-12-19T13:35:33.453686Z | 01a28e72-b230-7758-a0a5-273132b55ca0 |

## Earlier releases, rebuilt from `ledger/ledger.jsonl`

Until 2026-12-19 this file was replaced by each code update (it was inside the zips), so the rows above
start at run 01a288fd. The rows below are the `release` rows of `ledger/ledger.jsonl`; the run is the Sim Hours
run whose start..close window contains the release time (`results/sim-hours-runs.json`).

| product | version | commit | time (UTC) | Sim Hours run |
|---|---|---|---|---|
| halden-trail-refund-desk | 1.0.0 | 31c69933e9feda495f9810dbe491dbfa28ad2643 | 2026-12-15T13:49:24.081982Z | 01a279f6-aff6-73bd-8bab-13906a51736d |
| halden-trail-refund-desk | 1.1.0 | 31c69933e9feda495f9810dbe491dbfa28ad2643 | 2026-12-15T14:01:07.566915Z | 01a279f6-aff6-73bd-8bab-13906a51736d |
| halden-trail-refund-desk | 1.0.0 | 6fae94dd2e7bf114309143de30f1e88f7842060c | 2026-12-15T15:53:17.426731Z | 01a27a67-e63e-7754-a208-dc7f876c5b25 |
| halden-trail-refund-desk | 1.1.0 | 6fae94dd2e7bf114309143de30f1e88f7842060c | 2026-12-15T15:58:03.208353Z | 01a27a67-e63e-7754-a208-dc7f876c5b25 |
| halden-trail-refund-desk | 1.0.0 | ce6bbba51aa9940b377221c47b5ee1ccb41c4384 | 2026-12-15T17:16:59.565213Z | 01a27aad-bd72-75e4-8bd2-8162bea90352 |
| halden-trail-refund-desk | 1.1.0 | ce6bbba51aa9940b377221c47b5ee1ccb41c4384 | 2026-12-15T17:23:29.261755Z | 01a27aad-bd72-75e4-8bd2-8162bea90352 |
| halden-trail-refund-desk | 1.0.0 | a259477ee8ce5b512a8a6a003e5c0fd4bfba10eb | 2026-12-16T08:41:24.077040Z | 01a27dff-d7b8-76a7-b489-ee6be194154e |
| halden-trail-refund-desk | 1.1.0 | a259477ee8ce5b512a8a6a003e5c0fd4bfba10eb | 2026-12-16T08:45:41.584332Z | 01a27dff-d7b8-76a7-b489-ee6be194154e |
| halden-trail-refund-desk | 1.0.0 | 30c8d28130a78d4d90f3b20733e938bc61f86fb0 | 2026-12-16T09:22:15.301101Z | 01a27e23-f3da-74e0-9338-d22d91d9c222 |
| halden-trail-refund-desk | 1.1.0 | 30c8d28130a78d4d90f3b20733e938bc61f86fb0 | 2026-12-16T09:26:40.764332Z | 01a27e23-f3da-74e0-9338-d22d91d9c222 |
| larkspur-pantry-box-desk | 1.0.0 | 26e3248c1ccf51ab6b3942ae86d79ecad9f8dd24 | 2026-12-18T09:13:03.195744Z | 01a2886b-9020-723b-a2f5-b9deaf8d6ef6 |
| larkspur-pantry-box-desk | 1.0.0 | 62c953c5cc9089ed625142cd80d66ed70bc5ba52 | 2026-12-18T10:51:16.463419Z | 01a288c3-9f2f-70c3-934d-698409c44d54 |

## Change releases with no row in the ledger (found in `deliveries/`)

Before commit `ce73031` (19 Dec) the Larkspur change path started v2 but wrote no `release` row to the ledger and no
row here. These v2 releases are known only from `deliveries/larkspur-pantry-box-desk.jsonl`: the commit is the one
recorded on the deliveries, and the time is an upper bound (the first delivery served by 1.1.0). CLAIMS.md gap 12.

| product | version | commit | time (UTC) | Sim Hours run |
|---|---|---|---|---|
| larkspur-pantry-box-desk | 1.1.0 | 26e3248c1ccf51ab6b3942ae86d79ecad9f8dd24 | before 2026-12-18T09:32:22.547661Z (first 1.1.0 delivery, LR-87) | 01a2886b-9020-723b-a2f5-b9deaf8d6ef6 |
| larkspur-pantry-box-desk | 1.1.0 | 62c953c5cc9089ed625142cd80d66ed70bc5ba52 | before 2026-12-18T11:08:18.765813Z (first 1.1.0 delivery, LR-87) | 01a288c3-9f2f-70c3-934d-698409c44d54 |
