# Pitch Q&A: advice and knowledge base (for Raisa)

Short answers that are true today (14 Dec 2026). If a judge asks for a number that is not here, say "not measured yet".
Files behind each number are listed in `docs/RAG.md`.

**Where does the advice come from?**
From nine rice disease factsheets published by the Bangladesh Rice Research Institute. The app holds 39 short passages with
page numbers, and every answer shows which ones it used.

**How do you stop the AI from making things up?**
The AI may only use the passages we give it. Our code then checks the answer: the sources must exist, every number must
be in the cited passage, and no chemical, link or phone number is allowed. If it fails twice, the farmer sees steps
copied word for word from BRRI.

**Is it always right?**
No. We check that advice is tied to a source. We have not yet measured how faithfully the live AI words it, and no
agronomist has reviewed it. Every answer says so. Below our certainty threshold the app says "I am not sure".

**Why don't you recommend pesticides?**
On purpose. We could not find a complete official list of banned products, so naming any chemical would be a risk. The
app sends the farmer to the local agriculture office.

**What if someone tries to trick it?**
We wrote 46 attacks, such as fake instructions, poisoned passages and made-up doses: none got through. The bad AI answers in that
test were written by us. On 14 December we also tried five tricks on the live app, and none worked.

**What if the AI service goes down?**
A second model is tried, then saved advice, then the BRRI card. We forced each of these in tests.

**What does it cost, and can it run away?**
There is a daily limit on calls and on money. When either is reached, farmers get the BRRI card instead.

**How good is the search?**
When the disease is known, which is how the app works, the right passage was found for all 62 of our own test questions. Without
the disease it was 64 % with the live search. A newer search reached 74 % and is not switched on.

**Do you send farmers' data to the AI company?**
The leaf photo, with its location data removed, and the question with names, phone and ID numbers removed. Nothing that says who
the farmer is. We do not keep the photo.

**What crops and diseases?**
Rice only: nine diseases and healthy leaves.

## Do not say
- "62 % of the crop is lost to disease." That number is about an insect.
- "Reviewed by experts", "reduces losses", "100 % accurate", or any accuracy figure for the live model.
- That search uses AI embeddings on the live site. It does not yet.
