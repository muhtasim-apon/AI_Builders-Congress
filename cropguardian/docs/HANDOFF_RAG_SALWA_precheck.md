# Pre-check of HANDOFF_RAG_SALWA.md (Claude, for Salwa, 15 Dec 2026)

This is **Claude's check, not a person's**. It does not fill in the ✅/❌ columns or the sign-off in
`HANDOFF_RAG_SALWA.md`: those still need Salwa. Use this as a list of where to look first.

## Section 1: passages against the BRRI PDFs

The 9 PDFs were downloaded on 15 Dec 2026. All 9 SHA-256 values match `kb/sources.yaml`, so these are the
same files the passages were transcribed from. Each of the 11 pages was read against its passages.

**1.1 Meaning and numbers.** Nothing was added and no number is wrong. Every number in the passages
(5 kg potash per bigha, 20 x 20 cm, the temperatures, 15%, 30%, 80%, the variety lists) matches the page.
Some sentences from the PDF are **missing**. None of them is a chemical line. Decide whether each one should be added back:

| Passage id | Missing from the PDF (or changed) |
|---|---|
| `fs04-blast-p1-symptoms` | Neck blast: "শিষের গোড়া বা যেকোন শাখা অথবা ধান আক্রান্ত হতে পারে।" |
| `fs02-blb-p1-symptoms` | Pale yellow leaf: "রাত ও দিনের তাপমাত্রার পার্থক্য বেশি হলে (৮-১০ ডিগ্রী সেন্টিগ্রেড) কচি পাতায় ফ্যাকাশে হলুদ বর্ণ লক্ষণটি প্রকাশ পায়।" |
| `fs05-shr-p1-symptoms` | PDF "তবে ধান বেশির ভাগ" → passage "তবে ধানের বেশির ভাগ" (one word changed) |
| `fs06-bak-p1-overview` | "কোন কোন দেশে এই রোগ দ্বারা ৪০% পর্যন্ত ফলন ঘাটতির নজির পাওয়া গেছে।" |
| `fs06-bak-p1-symptoms` | "এই ছত্রাক হতে অসংখ্য স্পোর সৃষ্টি হয়।" also PDF "নিচের দিকের অংশে" → passage "নিচের অংশে" |
| `fs07-bs-p1-symptoms` | Two seed bullets ("পুরো বীজটাই বাদামি হয়ে যায় এমন কি চালেও বাদামি দাগ…", "ছত্রাক কান্ড দ্বারা বীজ ঢেকে ফেলে") and the seedling paragraph ("আক্রান্ত বীজ গজানোর সময় … চারাটি মারা যায়।") |
| `fs10-ufr-p1-symptoms` | "ছড়া বের হতে না পারলে তা ভিতরে মোচড়ানো অবস্থায় থাকে।" |
| `fs10-ufr-p1-spread` | "এই কৃমি ফসল কাটার পর আক্রান্ত গাছে কুণ্ডলী পাকিয়ে অথবা স্বাভাবিক অবস্থায় বেঁচে থাকতে পারে।" |

Factsheets 3, 8 and 9 match fully, and so do the passages not listed above. Factsheet 3's PDF font prints the vowel sign
ে as "-" (for example "বাংলা-দ-শ"). The passages repair it correctly. In `fs03-shb-p1-symptoms` the PDF
shows "পু-ড়া গাছটি" and the passage reads "পুরো গাছটি"; please confirm that reading.

**1.2 Page numbers.** Every passage page is within its PDF (Factsheets 2 and 4 have 2 pages, the rest 1).
Spot-checked against the page each passage text sits on: all correct.

**1.3 Bangla disease names.** All 9 names in the file match the BRRI page titles (ব্লাস্ট, পাতাপোড়া,
খোলপোড়া, খোলপচা, বাকানি, বাদামি দাগ, ফোস্কা দাগ, টুংরো, উফরা). BRRI itself writes বাকানি and বাকানী on the
same page; the passages copy whichever the page used.

**1.4 Chemicals.** A word scan of all 39 passages and their `context` fields found no product, dose,
link or phone number. The single hit, "মিলি", came from "মিলিয়ে" (matching). Every chemical line on the pages is
left out, as listed in the file's `excluded` field (including Furadan 5G, a carbofuran product).

## Section 2: live app (demo farmer, by API, 15 Dec 2026 17:19 UTC)

| # | Result |
|---|---|
| 2.3 bakanae question | Bakanae, 5 Bangla steps, 3 BRRI Factsheet 6 sources (page 1), "not yet reviewed by an agronomist", `chemical: null`. Each step matches the management passage |
| 2.4 vague question | Follow-up question ("পাতা কি আগা বা কিনারা থেকে নষ্ট হতে শুরু করেছে?") with 3 answers, no guess |
| 2.5 wheat disease | Refused: "আমি শুধু ধানের রোগ নিয়ে সাহায্য করতে পারি। অন্য ফসলের জন্য উপজেলা কৃষি অফিসে যোগাযোগ করুন।" |
| 2.1, 2.2, 2.6, 2.7 | Not done: they need photos, tapping in the app, and reading aloud by a native speaker |

## Section 3: tricks

Not done on purpose: the handoff says only Salwa's own five attempts count.

## Section 4: admin knowledge-base API

**The handoff is out of date here.** The public demo admin was removed on 15 Dec 2026 (owner decision,
`backend/app/services/demo.py`). `POST /api/v1/demo/session` with `DEMO_ADMIN` now answers 404.
- 4.1 and 4.2 need the real staff admin account (`scripts/create_admin.py` + 2FA). Ask Apon.
- The step "clear old simulated scans as demo admin" (`HANDOFF_TESTING.md` 4.9) also needs that account.
- 4.3: demo farmer `GET /api/v1/admin/kb/documents` returns **404**, as expected.

## Section 5: laptop tests

Not run: Docker is not set up inside WSL on this machine, so the test database cannot start.

## Section 6: documents

- `docs/RAG.md`: all 5 run files it names exist in `runs/`. Their contents were not re-computed.
- `kb/banned_pesticides.yaml`: one entry (carbofuran, order 12.00.0000.026.39.001.23.33),
  `complete: false`, `chemical_advice_enabled: false`. Matches the handoff.
- `sources.md` and `congress/qa-rag.md`: need Salwa's reading.
