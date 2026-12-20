# Offline computing probes

The three text sets contain **324 original examples** authored with an AI coding assistant, including the Chinese references and labels. They reflect topics and linguistic challenges found during a local course inventory plus broader computing, database and spreadsheet practice. They contain no slide exports, teacher audio or expert judgments. The sets use different lesson scenarios and formulations. Some technical vocabulary intentionally overlaps. Only use `dev` (144) and `tune` (80) for design. Reserve the 100 remaining cases for a frozen comparison.

Run from the checkout root in Windows PowerShell with the development dependencies installed. Select a checkout for the runtime with PYTHONPATH, keeping the evaluation scripts, input files, models and hardware fixed. Use a new output file for every comparison.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
python benchmarks/evaluate_computing.py output/classroom/assets output/text.json --split dev tune --require-gpu
powershell.exe -NoProfile -File benchmarks/synthesize_computing.ps1 -OutputDirectory output/irina
python benchmarks/evaluate_speech.py output/classroom/assets output/irina output/synthetic.json --origin synthetic --controls
```

Use the validated asset directory for the version under test. A device override in the environment takes precedence. Replace `--require-gpu` with `--device cpu` for a CPU run. See `--help` for whole-utterance context controls.

## Interpreting results

- One row is one Russian input. Only adjacent rows marked `yes` can see previous confirmed speech in the same scenario. Gold translations and annotations never go to the model.
- chrF uses sacrebleu defaults. Terms are semicolon-separated concepts with alternatives separated by a pipe. Recall counts concept hits once per cue. A fully matched cue must contain every marked concept. The continuation score is conditional on being a follow-up.
- Ordinary-language controls list explicit forbidden senses. Probe precision divides positive hits by positive hits plus triggered negative controls. It cannot detect arbitrary hallucinations. Chinese compounds can contain shorter labels. Code and English identifier checks require case and alphanumeric boundaries.
- Digit, unit, operator and relation-marker checks flag outputs for review. A paraphrase can be correct and a reversal can contain the right markers. Inspect changed outputs including numerical order, dropped operations, opposite polarity and additions separately. A high score alone cannot establish semantic safety.
- The **52 additional speech prompts** are development probes for recognition and segmentation. With Microsoft Irina they are synthetic. Raw WER uses the existing Russian tokenizer and edit distance. Spoken anchor recall looks for the marked words in the raw recognition (punctuation, case and ё normalized). Exact Latin copy and downstream Chinese concept recall are separate. In control runs each recording is also translated once with joined ASR words and once from the written input to help locate failures.

For authorized recorded speech, keep audio and reports outside the repository. Prepare an independent tab-separated manifest with the header of `speech.tsv` and one mono 16 kHz WAV named after each id. Use one standalone turn per file (up to two minutes), a true verbatim Russian transcript, one spoken anchor from it, a Chinese reference and relevant concept groups. Pass `--origin recorded --manifest <path>` and the recording directory. Keep recordings from different sources and synthetic results in separate runs. No network access is needed.

## Paired comparisons and semantic review

The original implementation is selected via `PYTHONPATH`. Use the same equipment, model and evaluation scripts with `output/unified-assets` from the older checkout. Keep the former vocabulary in that stage. Add `--split dev tune holdout` only for a frozen comparison.

```powershell
python benchmarks/compare_computing.py output/old.json output/new.json output/paired.json --split dev tune holdout --review benchmarks/computing/review-130.json
```

This rechecks the original TSV digest, row IDs and scores. The [review](review-130.json) records a side-by-side AI review of the original pair of 100 outputs. It uses the union of decision and object errors for the severe count. Omissions, additions and ambiguous cases have separate labels. A cue may have more than one label. The review is bound to the complete ordered output of each model. Omit `--review` for new outputs, then review them again. Never substitute reference strings into the recognizer or translation instructions.

Use `--context none --variant literal` to suppress inflections, spoken names and prior evidence. The `inflected` variant adds the agreed forms. The `full` variant adds spoken aliases. Compare `none`, `evidence` (prior evidence for matched terms only), `last`, `two`, `structured` and `production` with the same glossary. Use dev and tune only for these comparisons. The optional [matcher comparison](../compare_matchers.py) runs each alternative in a fresh interpreter with the [experimental packages](../../THIRD_PARTY_NOTICES.md).

## Continuous Windows session

The [GUI replay](../replay_computing.py) joins the speech clips with a one-second gap. The input WAV contains no labels. It goes through the actual engine, queues, Windows drawing and disk archives in a single run. Each recording is scored once, including any empty result. A cue that crosses a mid-gap boundary fails the alignment check. The word error count includes number formatting. The separate anchor score also accepts written Arabic digits for an unambiguous marked number. English names and initials require exact listed Latin identifiers. These strict probes can miss equivalent spellings.

```powershell
python benchmarks/replay_computing.py output/irina output/session-old --origin synthetic --checkout $TrustedOldCheckout
python benchmarks/replay_computing.py output/irina output/session-new --origin synthetic
```

Each trusted checkout must include its own staged resources and corresponding replay harness. Compare the decoded PCM hashes, manifest hashes and active backends in the two `score.json` files before reading the results. For your own local audio, use `--origin recorded --manifest my.tsv`. Continuous replay checks delivery and segmentation across turns, without simulating room acoustics or microphone noise.
