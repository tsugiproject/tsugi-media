# Ollama Caption Cleanup Research

**Tsugi Media — December 2026 | Revised December 28, 2026**

## Executive summary

We experimented with a second, local large language model (LLM) pass over the captions produced by Whisper. Our goal was to produce high-quality captions for technical courses, comparable to or better than captions obtained through Kaltura and Rev, without requiring a paid captioning service.

The experiment worked. Ollama can correct genuine transcription errors, especially technical terms that are difficult for Whisper. But the improvement is modest relative to the cost and complexity of running an LLM over every caption of every video. Much of what we wanted the LLM to do can instead be accomplished by improving Whisper's vocabulary, maintaining a course-specific replacement file, and using deterministic caption segmentation.

The final DJ4E experiment makes the trade-off particularly clear. Across 97 matching videos, the two local pipelines agree on 98.31% of normalized word tokens. Agreement with the same Kaltura captions is 94.53% with Ollama and 94.50% without Ollama. The final run took 1 hour 51 minutes 55 seconds, compared with approximately 13 hours for the earlier run, and applied deterministic replacements to 364 caption lines.

An early result influenced the design of the subsequent experiments: on our 32 GB M1 MacBook Pro, choosing a smaller local model did not reliably make caption cleanup faster. In our exploratory comparisons, the larger, programming-oriented Qwen model offered better technical editing and was at least competitive in elapsed time, sometimes faster than the smaller model. We quickly settled on `qwen3-coder:30b` instead of continuing to optimize around small models. Our practical starting point is to test the largest subject-appropriate model that fits comfortably in the available memory, rather than assuming that fewer parameters imply faster useful results. This was a hardware- and workload-specific engineering observation, not a controlled model-size benchmark.

Perhaps the most interesting result is that the expensive Ollama experiments helped us **develop better replacements**. The final Whisper-only run benefited from the accumulated knowledge of the earlier experiments. The AI's work was not wasted; its value can persist in the course configuration even when the model is no longer run on each video. This is a knowledge-transfer hypothesis supported by our engineering workflow, not an isolated measurement of how much each Ollama-suggested rule contributed.

The subsequent PG4E experiment provides a more direct test, using preserved Whisper captions and their linked Ollama outputs without publication-time substitutions. Of 14 videos, ten completed successfully (including two byte-identical outputs), and four were marked failed. Across the ten successful pairs, covering 1 hour 54 minutes 38 seconds of video, normalized word-token agreement was **99.81%**. A closer examination of the eight changed tracks found 75 textual edit blocks, including 40 case/punctuation changes and 35 normalized word changes. Existing replacement rules reproduced 19 of those blocks in a diagnostic text-only test, and two other changes conflicted with the rules. Some Ollama changes were plausible corrections, and some were plausible regressions. This is evidence about the scale and nature of the editing, not proof of accuracy.

The completed CA4E and CC4E experiments on December 27 extend that evidence. CA4E had 42 successful Ollama outputs from 43 videos, with 99.927% normalized word agreement and 21 entirely unchanged files. CC4E had 30 successful outputs from 49 videos: 13 long lectures were intentionally excluded, and six attempted jobs failed. Its successful outputs agreed with Whisper on 99.849% of normalized words, including 13 unchanged files. Across the three independent-source experiments (PG4E, CA4E, CC4E), we now have 82 successful pairs, 36 entirely unchanged outputs, and nearly 14 hours of successfully processed lecture material. These are descriptive measures of editing activity, not audio-verified accuracy.

The new configuration revisions demonstrate the practical value of the research. CA4E gained 16 rules (56 to 72), with 19 prospective matches in its raw Whisper captions and nine in Kaltura. CC4E gained 30 rules (134 to 164), with 64 prospective matches across all 49 raw Whisper tracks, including material for which no Ollama output exists. Its total rule hits rose from 326 to 389 in a flattened-text diagnostic. A subsequent deployment changed the published captions of six videos without changing the preserved candidate sources; no new transcription or local LLM inference was needed. Checking the actual C lecture source code in Git also established that some of Ollama's proposed identifier spellings were wrong.

A new hypothesis follows: the economics of Ollama depend on the **stage of a course's life**. While creating a course, an instructor may benefit from running Ollama on each new video, or a representative batch, to discover recurring recognition problems. As vocabulary and replacements mature, the value of repeated inference may decline. A mature course that mostly replaces or updates a few existing lectures should rarely need Ollama, except when new subject matter or a change in transcription model opens up a new set of errors.

Our conclusion is not that Ollama is useless. It is that **Ollama is more valuable as an optional refinement and a source of ideas for improving the caption pipeline than as a mandatory step in the production path.** We should retain the feature in Tsugi Media, but not normally configure it for an entire course.

The final architectural change is just as important as the decision to make Ollama optional. Tsugi Media is moving from a destructive, sequential caption pipeline to a source-preserving architecture. Raw Whisper captions, the output of an optional Ollama pass, Kaltura downloads, and future direct Rev imports are retained separately. The publishable captions are derived from a selected source with deterministic replacements and segmentation.

With per-course Git repositories preserving those sources and the evolving configuration, and ChatGPT in the loop reviewing Git diffs and proposing improvements, we can turn the captioning workflow into a repeatable research process. We can investigate how quickly course-specific knowledge accumulates, how much of Ollama's work can be distilled into replacement rules, and whether occasional exploratory AI runs are sufficient to maintain excellent captions.

## 1. What we set out to investigate

Technical lectures contain programming languages, commands, filenames, acronyms, product names, and source code identifiers. General-purpose speech recognition systems often recognize the spoken sounds but make mistakes in rendering those terms.

For example, a transcription may contain:

- “make migrations” when the instructor is referring to Django's `makemigrations` command.
- “Django admin start project” rather than `django-admin startproject`.
- “Dino KV” rather than Deno KV.
- “Cloud Flare” rather than Cloudflare.
- “asset database” rather than an ACID database.

We wanted to determine whether a local LLM could reliably repair these mistakes, whether the resulting captions approached professionally supplied captions, and whether the benefit justified the additional processing time.

We also wanted a solution that other teachers could adopt without access to the University of Michigan's Kaltura/Rev captioning arrangement.

## 2. The experimental pipeline

We used the local Tsugi Media command-line workflow, including its `tv captions` command, with Whisper's medium model (`ggml-medium.bin`).

The experiments involved three complementary techniques:

1. **Whisper vocabulary:** Supply course terminology as a prompt to the speech recognition model. This helps Whisper recognize the correct words in the first place. The vocabulary is subject to the Whisper prompt length budget, so the most important terms should come first.
2. **Deterministic replacements:** Apply a course-specific list of incorrect-to-correct text substitutions. Prefer precise, case-sensitive, whole-word or whole-phrase matches, with longer matches taking priority.
3. **Optional Ollama cleanup:** Give a local LLM the existing captions, course vocabulary, replacement guidance, and a course-specific editing prompt. Ask it to correct transcription errors while retaining the instructor's actual words, caption sequence, and timestamps.

We used a MacBook Pro with an M1 chip and 32 GB of unified memory for the local LLM experiments. The initial model exploration, described below, led us to select `qwen3-coder:30b` for the subsequent caption-cleanup runs. Even with that choice, full-course inference remained a significant computational undertaking.

The LLM prompt evolved toward editing numbered caption text rather than freely regenerating a WebVTT or SRT file. The important constraint was that the model should edit words, not change the timing or structure of the captions. It should not rewrite the lecture, improve the instructor's explanations, or silently correct intentional programming mistakes.

Each course maintained its own vocabulary, replacements, and LLM prompt. We used Git to inspect changes to the resulting SRT, VTT, and text files, and to iteratively improve the course-specific configuration.

### Initial local model exploration and selection

Before the course-wide caption experiments, we spent several days exploring local models and asking a seemingly straightforward question: could a small model do sufficiently good caption cleanup much more quickly than a larger model? A small model appeared attractive because our laptop had limited memory and we expected to process many hours of lecture video.

We installed and tried Qwen models of different sizes, including the general-purpose `qwen3:8b` and the programming-oriented `qwen3-coder:30b`. The 30-billion-parameter model fit in the 32 GB of unified memory on our M1 MacBook Pro in the local configuration we used. It could read existing Whisper captions, work with surrounding textual context, and return corrected caption text while being asked to preserve the numbered segments and timing.

Our practical observations were somewhat counterintuitive:

| Initial expectation | What we observed on the M1 |
|---|---|
| A smaller model should be substantially faster because it has fewer parameters. | The smaller models were not reliably faster for our caption-editing task. The 30B model was competitive with, and in some trials faster than, the smaller alternatives in elapsed time. |
| A smaller model might be good enough for corrections and save considerable processing time. | The larger model gave more useful and apparently more accurate technical corrections in our qualitative review. We saw no dependable speed advantage that justified accepting the reduction in quality. |
| Continued experimentation with smaller models might produce an optimal low-cost configuration. | We reached a satisfactory operational choice quickly and spent the subsequent research effort on prompts, caption sources, vocabulary, and reusable replacements rather than continuing a broad model-size search. |

These were early, exploratory observations, not a matched quantitative benchmark. The existing development record contains individual runtimes but does not provide a complete set of comparable per-model measurements, a fixed evaluation corpus, identical inference settings, or an audio-verified accuracy score for each model. We therefore do not claim a numerical speedup or an accuracy percentage attributable to model size.

**Model size is not a dependable predictor of useful end-to-end latency.** Parameter count alone does not establish how a model will perform on a given machine. Model architecture, quantization, hardware acceleration, memory bandwidth, context length, the amount of generated text, and the efficiency of the inference engine can all affect performance. The larger model's favorable behavior in our trials may reflect several such factors; we did not isolate them. The relevant comparison for this task is time to obtain a faithful, usable caption edit, including the cost of rejected outputs and review, not just tokens generated per second.

The resulting model-selection heuristic is: **begin with the largest suitable model that fits comfortably in available memory (including the runtime and context-window requirements), and validate it on representative examples.** Do not choose a small model solely on the assumption that it will be faster. A smaller model may be the right choice on different hardware, for a different workload, or if measured results favor it; however, our M1 experience showed that lowering the parameter count can cost quality without delivering a meaningful speed benefit. When the larger model is both more useful and as fast or faster, further small-model experimentation has little practical value.

There was also a subject-matter reason for choosing Qwen Coder. Our initial courses covered Python, Django, PostgreSQL, C, and computer architecture. Their captions contain source code, commands, filenames, APIs, acronyms, and intentionally incorrect examples. A model trained to work with programming material is a sensible candidate for identifying technical terms in context. For a Shakespeare studies course, for example, we would instead begin with a strong general-language or literature-appropriate model and evaluate its treatment of character names, archaic language, quotations, and literary terminology. The aim is not that every instructor should use Qwen Coder; it is to select a model suited to the discipline and the actual caption-editing task.

Once model selection was good enough for that purpose, we moved on to the central research question: how much of the larger model's useful work could be distilled into explicit, reusable course knowledge so that we would not have to run it over every video?

## 3. The experiments

### PY4E — Python for Everybody

PY4E was the initial testing ground for the local LLM caption cleanup workflow.

In one experiment, a dictionaries exercise (`09-Dictionaries/09-Dictionaries-Q-EX.m4v`) produced 28 updated captions during the cleanup stage. Another recorded sample cleanup took approximately 247 seconds; one complete caption processing run took approximately 15 minutes and 10 seconds. These are individual development observations, not a standardized benchmark or necessarily measurements of the same run.

The experiments demonstrated that the LLM could make useful corrections. They also exposed the latency associated with loading and running relatively large local models, processing batches of captions, and checking their output.

PY4E is particularly interesting going forward because new videos will be recorded incrementally. We can generate immediate Whisper captions, improve our course configuration as we review new material, and later request higher-quality captions through Kaltura where available.

### PG4E — PostgreSQL for Everybody

PG4E was a useful stress test because its lectures include database terminology, PostgreSQL tools, Deno, key-value databases, cloud services, and live programming demonstrations.

We iterated on vocabulary, replacements, and the Ollama prompt, ran additional caption passes, and examined the Git diffs.

A retrospective comparison of the 14 matching SRT files at commits `3009a22` and `c88aa66` produced the following:

| Measure | Earlier pass | Later pass |
|---|---:|---:|
| Normalized word tokens | 32,462 | 32,571 |
| Matched word tokens | 31,768 | 31,768 |
| Symmetric token agreement | 97.70% | 97.70% |

This is strong agreement between the two versions, not a measure of their accuracy against the audio. The runs were not a controlled Ollama-on versus Ollama-off experiment: configuration, transcription, and segmentation could also change.

The differences were revealing. Many involved ordinary speech variations such as “gonna” versus “going to,” “because” versus “cuz,” or “OK” versus “okay.” Others reflected recurring technical errors, including Deno/Dino, Cloudflare/Cloud Flare, NoSQL/no SQL, and ACID/asset.

We took the useful corrections and incorporated them into the next version of the PG4E vocabulary and replacement list. For example:

```text
asset and base architectures => ACID and BASE architectures
cloud flare workers => Cloudflare Workers
Dino applications => Deno applications
no SQL databases => NoSQL databases
asset semantics => ACID semantics
```

We deliberately did not globally replace ordinary words such as “asset,” “base,” or “view.” The distinction is important: a deterministic replacement should be generally safe in its specified context, rather than simply being an association that happens to be correct in one particular caption.

#### The independent-source PG4E experiment

After refactoring Tsugi Media, we ran Whisper and Ollama without applying the publication-time substitutions. This was much closer to the experiment we originally wanted: a direct comparison of the same Whisper output with and without LLM editing. The distinction between a raw candidate, an edited candidate, and a published caption is essential.

In commit `fd4c955`, all 14 Whisper sources were available, and eight Ollama sources had been saved. We verified the source file SHA-256 hashes and the recorded linkage of the Ollama candidates to their Whisper inputs. The eight pairs covered 97 minutes and 4 seconds of lecture content. Across them, flattened caption text contained 17,131 normalized Whisper tokens and 17,132 Ollama tokens, with 17,094 matched tokens (99.78% symmetric agreement).

We examined the case- and punctuation-sensitive whitespace-token differences before normalizing them. This produced 75 changed text blocks, not 75 captions or 75 distinct errors:

| Type of change | Reproduced by existing rules | Conflicted with existing rules | Not covered | Total |
|---|---:|---:|---:|---:|
| Case or punctuation only | 4 | 0 | 36 | 40 |
| Normalized word changes | 15 | 2 | 18 | 35 |
| **Total** | **19** | **2** | **54** | **75** |

The rule test used flattened text and longest-first replacement matching to identify overlaps with the existing configuration; it was not an end-to-end publication test. The existing rules matched 39 spans in the eight paired tracks and 80 spans across the 14 Whisper tracks. These matches are candidates for correction, not audio-verified improvements.

Examples of the useful-looking edits include `MatCuts` to `Matt Cutts`, `RDMS` to `RDBMS`, `Schemeless` to `Schemaless`, and `Dino-KV` to `Deno-KV`. Existing replacements already handled examples such as `NongoDB` to `MongoDB` and `VeriSight` to `VeriCite`. The capitalization of ACID and BASE also illustrates how frequently a model's work can overlap with simple normalization.

The conflicts are especially instructive. Ollama changed “an OSQL database” to “an SQL database,” while the existing replacement points toward “a NoSQL database,” consistent with the surrounding MongoDB discussion. It also changed “asset vendors” to “BASE vendors,” whereas the existing replacement points toward “ACID vendors,” consistent with the discussion of vendors responding to NoSQL. Neither example is independently audio-verified, but both demonstrate why committing every plausible LLM edit would be risky.

The 18 uncovered word-change blocks are opportunities for further inspection, not necessarily 18 new useful rules. Some may be ordinary speech normalization, one-off edits, or incorrect suggestions. A rule should be accepted only after verifying its meaning and checking its applicability elsewhere.

There was one remaining architectural issue: five of the eight Ollama tracks had a different number of cues from their Whisper counterparts because the earlier implementation applied segmentation while saving an Ollama candidate. The flattened word analysis is independent of cue boundaries, but these candidates should not be used as evidence of pristine original timing. The subsequent code change removed this source-level segmentation.

#### Completion, duplicate outputs, and failure accounting

At first a fill-in run appeared to produce no new Ollama results. This exposed a real operational defect: the old code did not preserve a successful result identical to Whisper, and did not adequately distinguish that outcome from failure. An unchanged result is useful research evidence; discarding it both biases the comparison and invites repeated expensive inference.

In PG4E commit `06c1eea`, the final state was:

| Outcome | Videos | Interpretation |
|---|---:|---|
| Successfully completed; changed captions | 8 | Available for edit-level analysis |
| Successfully completed; identical captions | 2 | Successful inference with no edits |
| Failed | 4 | No valid new Ollama candidate |
| **Total** | **14** | All have Whisper sources |

The two unchanged outputs were byte-identical to Whisper in SRT, VTT and TXT. The four recorded failures involved output truncation in two cases and generic cleanup failure in two cases. Across the ten completed pairs, the recorded duration was 1:54:38; 20,205 Whisper word tokens and 20,206 Ollama word tokens included 20,168 matched tokens, giving 99.8144% symmetric agreement. The hashes and linkage were verified for all ten completed candidates.

The four failures (4/14 in this particular run) are not evidence that 28.6% of all Ollama caption jobs will fail, nor can we infer what the missing outputs would have contained. We do not have a precise total runtime for these PG4E runs. The result does establish that operational reliability and complete outcome reporting matter in addition to word accuracy.

The important finding is the very small quantity of text changed in the successful outputs, together with a non-trivial amount of overlap with rules we already learned. This gives us a promising test case for determining whether model-assisted configuration development is more valuable than production-time model inference.

### DJ4E — Django for Everybody

DJ4E gave us the opportunity to examine an extended Whisper/Ollama run against a large collection of existing Kaltura captions.

The December 26 commit `dba1170` (“Super long run with oollama”) contained 99 Tsugi caption tracks, 97 of which had matching Kaltura SRT files.

A normalized, segmentation-independent comparison of those 97 pairs found:

| Measure | Tsugi Media | Kaltura |
|---|---:|---:|
| Word tokens | 200,765 | 193,057 |
| Matched word tokens | 186,147 | 186,147 |
| Symmetric token agreement | 94.53% | 94.53% |

Many differing tokens represented stylistic or formatting choices, not necessarily errors. For instance, the comparison found 703 instances aligned as “gonna” versus “going to,” 122 as “wanna” versus “want to,” and 69 as “gotta” versus “got to.”

Other differences were more important to the course: “list view” versus “listview,” “my site” versus “mysite,” and “make migrations” versus “makemigrations.” Such differences often depend on whether the instructor is discussing a concept in ordinary prose or explicitly naming a Python identifier.

We fed the findings back into the course vocabulary, replacements, and optional cleanup prompt. The replacement file gained precise command and path corrections such as:

```text
Python manage.py make migrations => python manage.py makemigrations
Django admin start project => django-admin startproject
python manage pi run server => python manage.py runserver
GitHub.com/csev/mini_jango => github.com/csev/mini_django
```

For ambiguous cases, the prompt instructs Ollama to make a change only when the context clearly establishes the intended identifier.

The important result is not that we established that Whisper plus Ollama beats Rev. We did not establish that. Rather, our local captions were in the same general ballpark as the external captions, and much of the remaining opportunity for improvement was concentrated in course-specific terms.

#### Final DJ4E full-course run: disabling Ollama

After examining the long Ollama run, we updated the course vocabulary, replacements, and optional cleanup prompt and improved the deterministic replacement and segmentation machinery. We then deliberately disabled Ollama and ran `tv captions --force --apply` on the same course. The resulting captions were committed as `568f0d8` (“A whisper only run”) on December 26, 2026.

The command log confirms the same Whisper medium model, 196 loaded replacement rules, 25 vocabulary terms included in the Whisper prompt (342 omitted for length), and a target of 72 characters per caption with 36-character lines.

**Processing cost**

| Measure | Final run |
|---|---:|
| Videos transcribed | 97 |
| Total video duration | 19h 48m 57s |
| Whisper and associated per-video processing | 1h 34m 29s |
| AI metadata generation (llama.cpp) | 17m 23s |
| Total reported runtime | 1h 51m 55s |
| Video duration / reported Whisper processing time | 12.58× |
| Caption lines patched by replacements | 364 |
| Videos with at least one patched caption | 50 of 97 |

The earlier full-course Ollama run took approximately 13 hours, according to the developer's contemporaneous account. The new end-to-end run took less than two hours, a roughly sevenfold speedup (about 86% less elapsed processing time). The previous runtime is approximate; it is not a separately instrumented Ollama-only timing. The new run still included a distinct llama.cpp metadata generation phase for titles and tags; that is not Ollama caption cleanup.

**Transcript results**

We compared the same 97 matching videos at `dba1170` (earlier run with Ollama enabled where applicable) and `568f0d8` (new run without Ollama). Both were compared with the same Kaltura SRTs, now stored in `caption-sources/kaltura/`. Caption boundaries, punctuation, and case were ignored by the token comparison.

| Comparison | Normalized tokens A | Normalized tokens B | Matched tokens | Symmetric token agreement |
|---|---:|---:|---:|---:|
| Earlier run vs. Kaltura | 200,765 | 193,057 | 186,147 | 94.53% |
| New run vs. Kaltura | 200,214 | 193,057 | 185,819 | 94.50% |
| Earlier run vs. new run | 200,765 | 200,214 | 197,102 | 98.31% |

The difference in agreement with Kaltura is only about 0.035 percentage points. This is the strongest evidence in our experiments that the improved non-Ollama workflow is a practical production alternative. It is not proof that the two pipelines have identical accuracy or that Ollama itself had no effect.

Many of the remaining differences concern contractions, such as “going to” versus “gonna.” Some are genuine technical-term candidates: the direct comparison aligned “owner list view” with “ownerlistview” 16 times and “make migrations” with “makemigrations” 12 times. It also aligned “polls” with “poles” 12 times, illustrating that the new run can still introduce or retain errors and that not all changes are improvements. These candidates require contextual review rather than unconditional substitutions.

**Caption presentation**

| Measure | Earlier run | New run | Kaltura |
|---|---:|---:|---:|
| Captions | 23,811 | 22,919 | 26,860 |
| Mean duration | 2.96 s | 3.08 s | 2.60 s |
| Shorter than one second | 1,863 | 1,261 | 69 |
| Shorter than half a second | 596 | 498 | 1 |
| Zero or nonpositive duration | 7 | 0 | 0 |
| More than two lines | 141 | 0 | 0 |
| Longer than seven seconds | 423 | 416 | 150 |
| Captions exceeding 72 characters | 148 | 5 | 0 |

The new run is structurally better than the earlier run, although there are still short captions and a few line-length exceptions to fix. These improvements should be attributed to changes in the deterministic segmentation pipeline, not simply to disabling Ollama.

**Where the replacements helped**

The log shows that the rules were selectively useful rather than applied uniformly to every lecture:

| Video or group | Patched caption lines |
|---|---:|
| Mini Django | 19 |
| PythonAnywhere installation | 37 |
| AutoGrader | 12 |
| Installation errors | 13 |
| Django models walkthrough | 40 |
| HTML and CSS lectures combined | 0 |

Fifty videos had at least one patch; 47 had none. A patch is a changed caption line/cue, not necessarily a distinct substitution or an independently verified correction. The observed concentration of patches in technical demonstrations is consistent with the intended role of the rules.

**A further configuration iteration**

A final review of the Whisper-only captions against the earlier Ollama results and Kaltura produced 73 additional replacement rules and 28 additional vocabulary terms. The replacement list grew from 196 to 269 rules, and the vocabulary from 367 to 395 terms. The new rules matched 174 occurrences in 36 videos in a longest-match-first scan of the existing flattened transcripts.

Examples include `managepy => manage.py`, `get context data => get_context_data`, `my func => myFunc`, `form as table => form.as_table`, and `poles application => polls application`. Existing high-value vocabulary terms such as `polls`, `mini_django`, `get_context_data`, and `form_valid` were moved forward in the list to improve their chances of fitting inside the Whisper prompt budget.

This was a proposed configuration update following the full-course run, not a measurement of improvements already published. The 174 matches are prospective text matches, not verified corrections against the audio or a count of SRT cues ultimately changed by Tsugi Media. The new configuration has not yet been evaluated on a held-out video set.

### CA4E — Computer Architecture for Everybody

CA4E provided a separate test of how much quality we could improve without rerunning Whisper or asking an LLM to process the lecture again.

We compared commit `3773d51` (“Replacements”) with commit `d5319fa` (“Segemented.”). This isolated the deterministic segmentation change across 43 existing caption tracks.

| Measure | Before segmentation | After segmentation |
|---|---:|---:|
| Captions | 3,883 | 6,470 |
| Average duration | 5.59 s | 3.36 s |
| Captions with more than two lines | 539 | 0 |
| Captions with more than 84 characters | 2,191 | 0 |
| Captions longer than seven seconds | 844 | 149 |
| Captions shorter than one second | 12 | 512 |
| Captions shorter than 0.5 seconds | 1 | 116 |
| Zero-duration captions | 0 | 0 |
| Overlapping captions | 0 | 0 |

All 43 caption tracks preserved their complete text, allowing for whitespace changes; their first and last timestamps were unchanged. SRT, VTT, and TXT remained consistent.

In the 41 matching comparisons with Kaltura, the segmented Tsugi captions averaged 3.36 seconds, compared with 3.27 seconds for Kaltura. Tsugi had 6,340 captions versus Kaltura's 6,264. No Tsugi caption exceeded 84 characters, whereas 179 Kaltura captions did. The normalized word-token agreement for these tracks was 96.58%.

The segmentation experiment still has a defect: splitting sometimes leaves an orphan word with an extremely short display time. One example displayed “the” for 120 milliseconds. Rebalancing the words and time between adjacent captions should address this, without requiring AI or another transcription pass.

The point of the CA4E experiment is that a large improvement in caption presentation came entirely from ordinary code. Caption readability and transcription accuracy are different problems; there is little reason to use a generative model to solve a layout constraint that a deterministic algorithm can enforce and test.

#### Completed independent-source CA4E run

The full run completed on December 26–27, 2026 (interim commit `5ccf426`, followed by `2a978e1` and completed commit `0f86e4b`). All 43 Whisper sources were preserved; 42 Ollama sources were produced, and the remaining attempt, `05-15-Digital-Gates-Instruction`, was explicitly marked failed because the model returned the wrong number of captions.

| Measure | Result |
|---|---:|
| Videos / Whisper sources | 43 |
| Successful Ollama sources | 42 |
| Byte-identical SRT, VTT and TXT outputs | 21 |
| Modified outputs | 21 |
| Failed attempts | 1 |
| Duration of successful pairs | 6:01:38 |
| Whisper word tokens | 60,510 |
| Ollama word tokens | 60,518 |
| Matched normalized word tokens | 60,470 |
| Symmetric normalized agreement | **99.927%** |
| Cues in successful pairs (each source) | 6,541 |
| Successful files with modified timestamps | 0 |

All 42 successful source pairs had matching recorded SHA-256 checksums and explicit hash linkage to the same Whisper input. The original timestamps and cue counts matched. This demonstrates that the source-preserving implementation and failure accounting worked on a complete run, correcting the earlier source-segmentation problem. The two welcome videos have byte-identical Whisper transcripts; they are counted as separate media entries, not independent speech samples.

The text-only analysis yielded 63 changed blocks, rather than 63 independent errors or 63 useful new rules:

| Type | Reproduced by existing rules | Conflicted with existing rules | Not covered in diagnostic | Total |
|---|---:|---:|---:|---:|
| Case or punctuation | 18 | 0 | 4 | 22 |
| Normalized word changes | 9 | 2 | 30 | 41 |
| Total | **27** | **2** | **34** | **63** |

We aligned whitespace tokens before normalization, and compared the fixed source against a longest-first, case-sensitive, whole-word/phrase replacement approximation. Exact edit-block overlap is conservative: a larger phrase replacement can correct the same underlying recognition mistake without reproducing an Ollama edit block exactly. It is not a simulated deployment nor a measure of beneficial correction accuracy.

The previous configuration already corrected `bomba` to `Bombe` and `Heinz-Dittsdorf competing museum` to `Heinz Nixdorf computing museum`. Several uncovered changes were repeated technical patterns:

- `CMOS knot` to `CMOS NOT` and `knot gate` to `NOT gate`.
- `exclusivore` to `exclusive or`, and `base to addition` to `base two addition`.
- `gait layout` to `gate layout`, `Z flat` to `Z flag`, and `hard-coded valuables` to `hard-coded values`.
- WebAssembly-related contextual uses of Watt/WAT.

This illustrates why ChatGPT and a course-aware human must review candidate rules across the corpus. A global `knot` to `NOT` substitution would corrupt a legitimate slide-rule and aviation example about a 15-knot headwind. Similarly, watt is a legitimate electrical unit in an electronics course. The new configuration deliberately preserves such usages.

Ollama also introduced potential regressions: `14` to `114`, a duplicated or unnecessarily expanded course title, and `1997` to `1977`. The last may reflect the model's historical knowledge, which is not evidence of what was spoken. These changes should not be accepted without checking the audio.

Across the 40 matching videos with all three candidate sources, normalized agreement with Kaltura was 96.424% for raw Whisper and 96.390% for raw Ollama. We know from the metadata that 37 of the 41 available Kaltura tracks are classified automatic and four edited. These are not a human-verified gold standard, and Kaltura shares some technical recognition errors with Whisper. The published captions at the completed commit were sourced from Kaltura for 41 entries and Ollama for two; their high agreement with Kaltura is therefore not an independent accuracy finding.

#### CA4E configuration refinement

Using ChatGPT to review the preserved course sources, we increased the deterministic rule count from 56 to 72 and the vocabulary count from 244 to 252; we also refined the optional Ollama prompt. The eight new vocabulary entries include exclusive or, CMOS NOT gate, combinational circuit, gate layout, Nixie display, Nixie tube, zero flag, and WebAssembly compiler.

The 16 new replacement rules matched 19 occurrences in the original Whisper corpus and nine in the Kaltura corpus in a flattened-text test. They matched none of the corresponding available Ollama text in that diagnostic, consistent with their targeting terminology Ollama had already corrected. The diagnostic explicitly retained the legitimate knot usage in the slide-rule lecture. This is a particularly promising example of a rule learned from one source being applicable to another source. The matches must still be reviewed for accuracy and safe deployment.

The full experiment was expected to take more than twelve hours of computation; the exact measured elapsed time was not captured here. The successful pairs represented about six hours of video, for which only 63 textual edit blocks were observed. For a mature architecture course, several useful new reusable patterns were discovered, but most captions were already very similar to their Whisper inputs.

### CC4E — C Programming for Everybody

CC4E presents a valuable contrast with CA4E. It contains historical readings of the Kernighan and Ritchie textbook, ordinary lecture discussion, live source-code demonstrations, and unusually difficult spoken identifiers, operators, and function signatures. It also contains many long lectures. The complete run was committed on December 27 as `20dfa83` (“Full ollama run”).

All 49 Whisper sources were preserved. There are 30 Ollama results and 19 explicit non-success records. Thirteen of those records are intentional exclusions due to the 25-minute lecture limit, not model failures. Among the remaining 36 attempted videos, six failed.

| Outcome | Videos |
|---|---:|
| Successful and byte-identical | 13 |
| Successful and changed | 17 |
| Excluded (25 minutes or longer) | 13 |
| Failed: wrong caption count | 4 |
| Failed: truncated cleanup | 1 |
| Failed: invalid SRT | 1 |
| Total | **49** |

The entire course contains 19:54:23 of lecture video, while the successfully paired subset represents 6:00:18. The long-lecture exclusion and actual processing failures matter: the successful subset is only about 30% of total lecture duration. We must not infer that the remaining hours would have shown the same agreement.

| Measure on successful pairs | Result |
|---|---:|
| Whisper word tokens | 59,654 |
| Ollama word tokens | 59,648 |
| Matched normalized word tokens | 59,561 |
| Symmetric normalized agreement | **99.849%** |
| Cues per source | 6,471 |
| Files with unchanged cue timing | 30 |
| Byte-identical SRT, VTT and TXT outputs | 13 |

Again, every successful pair had verified SHA-256 source linkage. Across the 30 pairs, 90 text edit blocks were found using the same conservative flattened-text alignment method.

| Type | Reproduced by existing rules | Conflicted with existing rules | Not covered in diagnostic | Total |
|---|---:|---:|---:|---:|
| Case or punctuation | 0 | 0 | 8 | 8 |
| Normalized word changes | 25 | 0 | 57 | 82 |
| Total | **25** | **0** | **65** | **90** |

The absence of a diagnostic conflict does not establish the absence of model errors. One string implementation lecture accounted for 28 of the blocks, mostly variants of `pystr`, demonstrating that the number of edit blocks can exceed the number of distinct reusable error patterns. Some pre-existing rules produced more precise complete identifiers (such as `pystr_new`) than Ollama's partial correction, so the exact overlap count understates the extent to which the underlying error is already addressed.

#### Using the original lecture code as an additional source of evidence

CC4E demonstrates a useful extension to the research loop. ChatGPT reviewed not only the candidate captions, but also the associated course repository, `csev/cc4e` at `be887af`, including `lectures/code/cc_03_02.c`, `cc_03_03.c`, `cc_03_04.c`, and `epilogue/p1str.c`.

The source code establishes that the correct identifiers include `pystr_assign`, `pylist_new`, `pylist_append`, `pylist_del`, `pydict_new`, `pydict_find`, and `p1str_assign`. Ollama rendered several list functions as `PyList_new` and `PyList_append`, which is incorrect capitalization for the shown C implementation. It also changed `pydict_find` and `pydict_new` to their `p1dict` counterparts, although the original examples use the distinct earlier implementation. Another edit reconstructed unclear text as `Point(4, 5)`. The code can verify the spelling of an identifier, but it cannot by itself establish exactly what was spoken in a live lecture. We therefore preserve distinctions between identifiers rather than trusting the edited text.

Examples of new deterministic rules derived from the review include:

```text
KNRC book => K&R book
eleph => elif
Pyster => pystr
PyList new => pylist_new
PyList append => pylist_append
pyster assign => pystr_assign
Carnegie Enrichie => Kernighan and Ritchie
Object Tornado Theory => Object Oriented Theory
Realloc => realloc
```

The configuration was expanded from 134 to 164 rules, and from 381 to 394 vocabulary terms. The optional prompt was updated to retain unchanged captions, avoid confusing identifier families and reconstructing code, preserve numerical values and complete the SRT.

#### The payoff: reuse on long lectures without another inference run

The original 134 rules matched 326 spans across the 49 raw Whisper tracks. With the new configuration, the 164 rules matched 389 spans in the same flattened-text diagnostic. The 30 new rules accounted for 64 prospective spans, one of which displaced a previously matching rule, yielding a net 63 additional matches. On the 30 available raw Ollama sources, the new rules found three prospective matches and total rule hits rose from 20 to 23.

Crucially, the newly learned rules work just as easily on long lectures as on short lectures. The 64 new-rule matches included videos that were excluded from Ollama or had no successful output. We therefore gain practical value from the expensive inference even outside the subset that the model could process. The long-duration exclusions are not a randomized held-out validation set; these are prospective matches across the corpus, not a proven generalization rate.

After installing the new configuration and redeploying, a Git working-tree status supplied by the instructor showed exactly six published video tracks changed, each in SRT, TXT and VTT. All three configuration files changed, but no files under `caption-sources/` appeared among the changes. The six tracks included long lecture material and videos previously without successful Ollama output, as well as previously edited material. This is an observed redeployment outcome, not an inference-time benchmark or a verification of each changed word. The sources remained intact and the publication changes did not require a new Whisper or Ollama run.

No Kaltura candidate tracks were present in CC4E at the inspected commit, so no independent vendor comparison is reported.

### Cross-course independent-source results

The newer source architecture makes it possible to summarize PG4E, CA4E and CC4E on comparable terms. These counts concern successful paired sources and known run outcomes, not an accuracy evaluation.

| Measure | PG4E | CA4E | CC4E |
|---|---:|---:|---:|
| Whisper input files | 14 | 43 | 49 |
| Successful Ollama results | 10 | 42 | 30 |
| Entirely unchanged results | 2 | 21 | 13 |
| Unchanged share of successful results | 20.0% | 50.0% | 43.3% |
| Actual failures | 4 | 1 | 6 |
| Intentional exclusions | 0 | 0 | 13 |
| Duration of successful pairs | 1:54:38 | 6:01:38 | 6:00:18 |
| Normalized word agreement | 99.814% | 99.927% | 99.849% |
| Text edit blocks | 75 | 63 | 90 |
| Blocks reproduced by existing rules in diagnostic | 19 | 27 | 25 |

Across the three runs, 106 Whisper inputs yielded 82 successful Ollama candidates, 11 actual failures and 13 intentional exclusions. Thirty-six of the 82 successes (43.9%) were unchanged. The combined successful pairs cover 13:56:34 and 140,369 Whisper word tokens versus 140,372 Ollama tokens, with 140,199 aligned equal tokens, or approximately 99.878% symmetric agreement. In the 228 recorded edit blocks, at least 71 were reproduced by the existing rules in the diagnostic comparisons. These pooled descriptive statistics weight larger transcripts more heavily and should not be interpreted as a population estimate. The courses differ in content, configuration maturity, lecture lengths, and model completion outcomes; the figures demonstrate consistent small amounts of editing in the successful outputs, not a causal relationship between course age and model utility.

Of particular interest is the difference between the number of edited tokens and the number of new reusable rules. We used the accumulated discoveries to make the following additional configuration revisions:

| Course | Rules before | Rules after | New rule matches in all raw Whisper sources |
|---|---:|---:|---:|
| CA4E | 56 | 72 | 19 |
| CC4E | 134 | 164 | 64 |

The new rules also reached nine CA4E Kaltura occurrences. These counts are prospective matches on fixed sources, not independently audio-verified corrections, and should not be added to or conflated with edit-block counts. The broader utility of a reusable configuration is that even material the local LLM is unable or unwilling to process can benefit from the knowledge learned elsewhere.

## 4. Why the Ollama pass adds relatively little value

### Many useful corrections can be captured once and reused

When the local LLM corrects the same technical word or phrase repeatedly, we do not need to pay the computational cost of rediscovering the correction in every video. We can add a precise rule to the course replacement file.

The replacement file becomes a small, auditable body of knowledge about the course. We can use Git to review every rule, remove unsafe substitutions, and apply new corrections to existing captions without retranscribing the audio.

Vocabulary works in a similar way but earlier in the pipeline: it gives Whisper a better chance of recognizing the correct term in the first place.

### The most interesting outcome: using Ollama to learn the rules

The final comparison should not be read as a reason we should never have run Ollama. In fact, the earlier runs were part of the process of improving the replacement file. If we had simply switched off Ollama at the beginning, we would not necessarily have had the same configuration that performed so well in the final experiment.

We can treat Ollama as an exploratory editor: generate alternatives to the Whisper captions, inspect the diffs, identify recurring recognition mistakes, and turn the safe, context-specific patterns into deterministic replacements. An external caption source such as Kaltura and a periodic review with ChatGPT can help validate and expand those candidates. Ambiguous or genuinely contextual changes need not become global rules.

A useful distinction is between two kinds of AI work:

- **Per-video inference:** Ask an LLM to solve the same transcription problem every time it occurs, paying the runtime cost for each video.
- **Course-level learning:** Use AI and human review occasionally to discover recurring errors, then store the accepted corrections as vocabulary and replacement rules that are cheap to apply on every subsequent run.

The second approach amortizes the cost of the AI experiments across an entire course and future semesters. The replacement file is a durable record of what we have learned. It can also improve captions from other sources, including imported Kaltura/Rev captions, with suitable contextual safeguards.

This is not fine-tuning a neural model. It is transferring useful observations from a model-assisted research process into explicit, testable domain knowledge. It is often easier to debug, review, version, and share than another layer of generative inference.

The final experiment is especially interesting because the no-Ollama pipeline was not our original baseline. It inherited improvements made during the Ollama research. Its 98.31% agreement with the earlier captions and almost unchanged agreement with Kaltura are compatible with the idea that much of the practical value of the LLM can be retained in the configuration. However, we did not track the provenance and effectiveness of every replacement, so we cannot assign a causal percentage of the improvement to Ollama-generated suggestions.

The completed CA4E and CC4E experiments add concrete examples of this mechanism. With 13 entirely unchanged CC4E outputs and 21 entirely unchanged CA4E outputs, much of the inference did no textual editing at all. Yet the relatively few recurring errors in successful outputs supported new rules applicable to broader corpora, including different caption sources and excluded lectures. That is the value of learning reusable corrections rather than merely producing a new transcript. The CC4E code repository provides a further independent constraint on proposed identifier corrections, helping the research process avoid importing the model's mistakes into reusable configuration.

### Course development versus course maintenance

An important implication is that a course is not a stationary collection of media. The first lectures in a new course establish terminology and recurring transcription mistakes; later lectures often repeat them. Once the course is complete, most maintenance consists of revising or replacing a relatively small fraction of the videos, often using the same vocabulary and concepts. The optimal use of Ollama may therefore change over the life of the course.

| Stage | Suggested use of Ollama | Primary goal |
|---|---|---|
| New course development | Run on new videos or representative batches as they are produced | Discover terminology, recognition errors, and useful replacements |
| Course refinement | Select representative or unusually difficult videos | Improve the configuration and validate rules on unseen material |
| Mature course maintenance | Usually omit; transcribe new videos with the accumulated configuration | Publish quickly; reuse previously learned rules |
| New topic or major revision | Reintroduce selectively | Identify new error patterns and update configuration |

This does not imply that every new course needs Ollama or that a mature course never does. The instructor may already have excellent captions from another source, and a new software framework, speaker, recording setup, or Whisper model may create a new set of errors even in a mature course.

The hypothesis is one of **diminishing marginal returns in reusable course knowledge**. We expect the number of useful new rules discovered per hour of lecture, and the number of corrections that cannot already be handled by the existing configuration, to decline as the course matures. We should measure those quantities rather than select an arbitrary number of runs. When held-out quality is good and additional discoveries become consistently small relative to compute and review time, it makes sense to stop routine inference. Restart it when there is a specific reason to learn something new.

This also changes the cost model: an overnight model run during course development may be a worthwhile research investment if its safe discoveries are reused for years. The same overnight run on an already well-tuned course may yield little new information. The value of the experiment is not limited to the video on which Ollama happens to run.

### A textual LLM does not have access to the original audio

Ollama sees the captions and their surrounding textual context. It can infer that “Dino applications” probably refers to Deno applications, but it cannot directly hear what the instructor said. If words were omitted by Whisper, it may not have enough evidence to recover them. It may also decide that a correct but unusual statement needs to be rewritten.

A human captioner listening to the original audio has a different kind of evidence available.

### More changes do not necessarily mean better captions

Differences between caption versions include contractions, punctuation, capitalization, number formatting, word wrapping, and segmentation. These can create enormous Git diffs even when the lecture text has hardly changed.

In an educational setting, changing the actual words of the instructor can be worse than preserving a false start or grammatical imperfection. A model that silently repairs a deliberately broken command can undermine the very example that the instructor is trying to teach.

We prefer faithful captions with targeted corrections to polished but potentially inaccurate prose.

### A mandatory second AI pass is expensive and complex

Whisper transcription already takes substantial time over a course containing dozens or hundreds of videos. A local LLM pass adds more processing, model memory requirements, batch management, prompt maintenance, and validation. On our M1 hardware, this turned full-course iterations into lengthy operations.

The deterministic replacement pass is comparatively inexpensive, repeatable, easy to inspect, and reusable across caption sources. Segmentation can likewise be performed on existing caption files without running Whisper again.

Even if newer hardware reduces Ollama's runtime, it does not remove the need to verify that its changes are faithful to the lecture.

## 5. The production workflow going forward

### A source-preserving architecture

The earlier implementation often used the caption files themselves as working files: Whisper wrote them, replacements modified them, Ollama optionally edited them, and segmentation reshaped them. Git history helped us reconstruct intermediate states, but successive operations could obscure which transformation introduced a particular change. A new transcription could also overwrite the existing published captions.

The new design makes the distinction explicit: caption generation and caption publication are separate activities. Each candidate source is preserved as produced or received, before applying publication-time replacements and segmentation. Ollama's result is a separate derived candidate, with a recorded relationship to the Whisper source it edited. It does not overwrite its Whisper input.

```text
                          Original video/audio
                                  |
                 +----------------+----------------+
                 |                |                |
              Whisper          Kaltura       Direct Rev import
          + course vocabulary   download       (when available)
                 |                |                |
                 v                v                v
          Whisper source    Kaltura source     Rev source
                 |
                 +-- Optional Ollama + cleanup prompt
                          |
                          v
                     Ollama source

          Whisper | Ollama | Kaltura | Rev
                           |
                    Select source per video
                           |
              Deterministic course replacements
                           |
                Segmentation and validation
                           |
                 Published SRT / VTT / TXT
```

The core independent-source architecture is implemented in Tsugi Media (commit `a7dedab`), and its handling of Ollama failures, unchanged results and source segmentation was refined in `1acfcc6`. Not every prospective source adapter or research metadata field is necessarily implemented. Kaltura may itself deliver Rev captions; its delivery mechanism and the captioning provider should be recorded separately when known, rather than treating the same track as two independent observations.

The source collections belong under a clearly identifiable directory hierarchy, such as `caption-sources/`, with one collection per source and matching video-relative paths. The published captions remain in `captions/`. The source files can be updated when we explicitly regenerate or re-download a source, but publication must not modify them. Git retains earlier revisions. Missing sources should remain missing rather than being filled silently from another candidate.

The subsequent PG4E run made additional provenance requirements concrete. An Ollama source should be linked to the exact Whisper source it edited, and a successful unchanged result should be saved just as a changed result is. A failed attempt should have an explicit status, a reason, and the hash of the attempted Whisper input. The `1acfcc6` change adds this accounting and avoids repeated automatic retries of an already failed input without a force request or a changed Whisper source. It also retains an existing valid candidate if another attempt fails and removes unintended segmentation of saved Ollama sources.

One edge case remains worth testing: if a valid Ollama candidate already exists for an older Whisper hash and generation against a newer hash fails, the earlier candidate can be preserved without recording the new failure in the same way as a missing-source failure. The research record should distinguish a stale valid candidate from a failed attempt against the current input. The implementation review ran 76 focused tests successfully; the broader suite had the same ten pre-existing failures/errors as the baseline in that environment.

The architecture separates three different kinds of configuration:

- **Vocabulary:** Influences the Whisper transcription itself. Testing a changed vocabulary requires another transcription of the selected audio.
- **Ollama prompt:** Influences the optional derived Ollama source. Testing a changed prompt requires an Ollama run, but not necessarily another Whisper run.
- **Replacements and segmentation:** Operate downstream of source selection, making it possible to regenerate and compare published captions without paying for another model run.

This separation is particularly valuable when a two-word replacement crosses a line or caption boundary. We can test the replacement and segmentation code independently of speech recognition and LLM editing.

For instructors without Kaltura or Rev access, the local Whisper pipeline remains a useful standalone solution. It can generate captions quickly enough to support publishing and can be continually improved without a recurring captioning bill.

For Dr. Chuck's University of Michigan courses, there is an unusual historical advantage: eligible videos can receive human Rev captions through Kaltura under the university's accommodation arrangements. When that service is available, it makes sense to use those captions as the preferred source after they return, then apply our own carefully chosen technical replacements. The economics of that decision will not necessarily be the same for other Tsugi Media users.

For DJ4E, the final experiment confirms that we can keep Whisper transcription available and omit the Ollama configuration for normal production runs, while using the high-quality Kaltura/Rev captions where available. For newly recorded PY4E material, the workflow can be incremental: generate Whisper captions each week, examine errors, update vocabulary and replacements, optionally experiment with Ollama, and compare with later Kaltura/Rev captions.

We will also continue to use ChatGPT or another capable assistant periodically to inspect caption diffs and suggest improved vocabulary, replacement rules, and cleanup prompts. This shifts much of the AI effort from processing every video to improving the reusable configuration for the entire course.

### Git as the research record

Each course has its own Git repository, such as `dj4e-media`, `pg4e-media`, and `ca4e-media`. The repositories already contain the course's caption files, `media.yaml`, and the vocabulary, replacement, and prompt files in `whisper/`. We have been using those repositories to reconstruct the research: for example, comparing DJ4E commits `dba1170` and `568f0d8` against the same Kaltura caption set.

With the new source-preserving architecture, Git becomes more than backup or publication history. It is the versioned record of both the evidence and our accumulated knowledge.

- Independent source collections preserve the text and timing supplied by each captioning process.
- Configuration diffs show the actual vocabulary additions, replacement rules, and prompt refinements accumulated over successive experiments.
- Published captions are derived artifacts that can be compared with earlier publications and with the preserved sources.
- Commits identify reproducible experiment inputs and outputs. When practical, source generation, configuration changes, and publication should be committed separately so that a comparison has a clear meaning.

A small run record can identify the media file or hash, source revision, model and version, effective Whisper prompt, Ollama prompt and model when used, configuration commit, processing times, and output source selected for publication. We do not need an elaborate experiment database to get started; Git and a short run manifest or log are sufficient. Recording media identity matters when a lecture is replaced with a new recording under the same filename.

This also means an improvement discovered today can be revisited next semester. We can take a fixed historical source, apply a new rule set, and inspect precisely what changes without disturbing the current publication or retranscribing the lecture.

### ChatGPT in the research loop

ChatGPT has already played a second, distinct AI role in this project. Ollama runs locally and edits individual captions; ChatGPT examines the results at the level of the course repository. It can inspect Git history, align the text of different caption sources independently of cue boundaries, count recurring disagreements, examine surrounding text, and propose revisions to the three configuration files.

The instructor remains responsible for deciding what is a real correction, what is merely a stylistic difference, and what is spoken code versus ordinary language. ChatGPT is not assumed to know what the instructor said. Its suggestions should be reviewed against the caption context and, when necessary, the original audio or teaching materials.

An iterative research workflow could look like this:

1. Generate Whisper captions with the current course vocabulary and commit the pristine source files.
2. On a representative group of videos, run the optional Ollama pass; retain the results independently. Import Kaltura or Rev captions when available.
3. Have ChatGPT inspect the repository and compare the sources and configurations. Ask it to identify recurrent recognition errors, corrections unique to Ollama, and ambiguous changes that require review.
4. Review the proposals. Accept narrow, reliable replacement rules, add or reprioritize useful vocabulary, and improve the optional editing prompt. Commit those changes with the supporting evidence or a concise explanation.
5. Rebuild published captions from the chosen source with the new configuration, then compare the old and new output. Validate a sample against the lecture audio.
6. Repeat on new material while monitoring the number of accepted new rules and their effectiveness. Run the expensive AI steps again only when necessary.

A model-assisted code or caption review is not ground truth. ChatGPT should preserve both successful and rejected candidates when they are useful research evidence, flag uncertainty, and avoid promoting an apparent correction merely because two caption sources happen to agree.

This is the complementary division of labor that emerged during the experiments: Whisper handles the audio, Ollama can explore contextual edits, ChatGPT analyzes the larger corpus and proposes durable course knowledge, Git preserves the evidence and knowledge, and ordinary code applies the accepted decisions reliably and cheaply.

## 6. What should remain in Tsugi Media

- Keep the Ollama cleanup feature, configuration options, and per-course prompts. Do not remove the functionality merely because we choose not to configure it for a particular course.
- Allow Whisper to operate independently of Ollama.
- Make vocabulary and replacements useful for both automatically generated and imported caption files.
- Retain the ability to reapply replacements and run segmentation on existing captions without rerunning either AI model.
- Preserve every candidate source independently from publication; keep its transcript and timing intact until explicitly regenerated or refreshed. Validate sequence, duration, overlap, line length, and output consistency in the derived published captions.
- Make replacements safe across caption boundaries and continue improving the deterministic segmenter to eliminate very short orphan captions.
- Use Git diffs as a low-cost feedback mechanism for improving course-specific configurations.

## 7. Limitations and interpretation of the results

These experiments were engineering research intended to improve a real production workflow, not a controlled academic evaluation of speech recognition.

The corpus comparisons above were calculated by extracting caption text, lowercasing it, tokenizing words (including numeric tokens and contractions), and aligning the resulting token sequences in video order. Agreement is twice the number of aligned equal tokens divided by the combined token counts. Punctuation and cue boundaries are ignored, but number representations and word splits may still differ. This is a reproducible agreement measure, not word error rate (WER) against verified ground truth.

Kaltura is a delivery platform; its tracks may come from automatic or human captioning services. We should not assume that every comparison track was independently verified human Rev output. Neither vendor captions nor Whisper captions were treated as unquestionably correct. We also did not listen to every recording to verify individual errors or audio synchronization.

The earlier end-to-end Git comparisons include changes in Whisper input configuration and other caption processing, so they cannot isolate the exact marginal accuracy gain of Ollama. The independent-source PG4E, CA4E, and CC4E comparisons improve isolation substantially and quantify overlap between observed edits and existing rules, but it does not establish the proportion of verified beneficial Ollama corrections that deterministic rules could replace. Nor have we established that the local pipeline beats human Rev captions on accuracy. The observed recurrence of technical errors and the cost of local cleanup support our operational decision, rather than a universal statistical claim.

The initial model-selection observations have a separate limitation. We did not conduct a controlled speed or accuracy comparison across model sizes, model families, quantization levels, or hardware platforms. The reported preference for Qwen Coder 30B over smaller local models reflects our qualitative development experience on one M1 machine, and model specialization and size differed together. Generalizing the selection heuristic would require matched inputs, comparable inference settings, measurements of wall-clock runtime and output validity, and audio-verified assessment of corrections and regressions. In particular, a larger model that only barely fits or spills to slower memory may perform worse; the practical recommendation is a starting point for local testing, not a universal scaling law.

The PG4E completion results also have a selection limitation: the ten successful cases are not necessarily representative of the four failed cases. A study of the technology's practical utility must report all attempted files and outcomes, not only cases with a usable edited output. Similarly, the initial eight changed tracks were a useful diagnostic sample rather than a randomly selected evaluation set.

CC4E introduces a particularly important selection limitation: 13 videos were excluded at the 25-minute limit and six attempted runs failed. The paired subset represents roughly 30% of the course duration. As a result, its 99.849% agreement cannot be extrapolated to the long lectures or treated as an estimate of the entire corpus. CA4E includes two media entries with identical Whisper transcripts. The cross-course summary is descriptive, and the configuration match counts do not establish accuracy or causal improvement in the absence of audio review. Checking the actual course code improves confidence in identifier spellings, not the fidelity of the spoken transcript.

A future controlled experiment could freeze one set of Whisper captions, apply the same deterministic replacements to two copies, enable Ollama in only one branch, and manually verify the changed words against the audio. This would measure the genuine incremental corrections, introduced errors, and runtime of the Ollama pass. To test the knowledge-transfer hypothesis separately, we could also compare the original replacement file with the learned replacement file on a held-out set of videos, keeping the raw Whisper output fixed and manually verifying the changes. This would help quantify the lasting value of model-assisted rule development.

## 8. Research questions enabled by the new architecture

The original experiments suggest a useful operational decision, but the independent source collections make much more rigorous experiments possible. These are future research questions, not results that have already been established.

### 8.1. What is the marginal benefit of Ollama?

For a fixed raw Whisper source, create two candidate publications: one from Whisper and one from its Ollama-edited counterpart. Apply exactly the same version of the deterministic replacements and segmentation to both. Measure the resulting differences, the runtime of the Ollama stage, and the number of genuine corrections and introduced errors after review against audio.

This isolates Ollama's incremental contribution far better than comparing two end-to-end runs with different vocabulary and replacement configurations.

#### A four-way experiment with frozen sources and configuration

The new architecture makes a factorial comparison inexpensive once the candidate sources have been generated:

| Candidate | Caption source | Publication rules |
|---|---|---|
| A | Fixed Whisper | Baseline replacements |
| B | Same Whisper | Improved replacements |
| C | Ollama derived from that exact Whisper source | Baseline replacements |
| D | Same Ollama candidate | Improved replacements |

Run the same segmentation and validation on all four. Keep the actual Whisper prompt, model and decoding settings, audio, and Ollama prompt and model fixed while generating the sources. Since Ollama may itself receive vocabulary and replacement guidance, record precisely which guidance was used; do not silently regenerate C and D with differing prompts. For the retrospective PG4E test, the no-publication-substitution candidates can also be compared with an empty replacement file.

- **A to B:** How much can the learned configuration improve Whisper without additional inference?
- **A to C:** What editing benefit does Ollama provide under baseline rules?
- **B to D:** How much incremental benefit does Ollama provide after we have learned better rules?
- **C to D:** Do the rules complement Ollama or mostly duplicate its work?
- **B versus C:** Can a tuned, inexpensive Whisper workflow approach or exceed the older model-assisted workflow?

Compare each branch against audio-verified reference material, focusing on technical terms, genuine corrections and regressions. Use a held-out set that did not inform the improved rules. An overlap count alone cannot establish whether a change is correct. Imported Kaltura and Rev sources can be evaluated with the same two rule configurations, but are not interchangeable with the Whisper-derived branches.

Record command parameters, Git commits, rule versions, runtime, and success status. The key interaction is whether the incremental benefit of the Ollama branch shrinks when the replacements improve. If it does, and the learned rules generalize to unseen material, that provides much stronger evidence for the course-level learning hypothesis.

### 8.2. Can Ollama be used only a few times to learn the course?

Compare the initial configuration with each subsequent learned configuration, holding a set of pristine Whisper inputs fixed. Track accepted new rules, rejected or unsafe candidates, distinct rule hits, corrected and incorrectly changed terms, and remaining errors per hour of material. Compare an Ollama-assisted discovery process with a process that learns from Whisper/Kaltura comparisons alone, with comparable review effort.

The hypothesis is that early exploratory Ollama runs on representative material will yield many reusable corrections, while subsequent rounds yield fewer. If that is true, we can stop routinely running Ollama when its incremental discoveries become small relative to its cost. It may still be useful when a new lecture introduces unfamiliar terminology, or when a course is substantially revised.

To avoid overfitting to captions we have already inspected, reserve a set of representative videos whose captions were not used to develop the rules. Evaluate learned replacements on those held-out videos. A genuinely reusable rule should improve unseen material without introducing disproportionate errors.

A lifecycle study should compare early course development with later maintenance. Track cumulative hours of lecture used for discovery, useful validated rule discoveries per hour of new material and per hour of AI processing, remaining verified error rates in unseen videos, the share of unchanged model outputs, and failed attempts. Include new-topic lectures separately from routine updates. This can guide a policy of using Ollama frequently early in course development, less often as the configuration stabilizes, and selectively when terminology or content changes. PY4E provides a prospective opportunity to measure this rather than infer it retrospectively.

### 8.3. Does the value of learned rules transfer between caption sources?

Apply one frozen replacement configuration to each preserved candidate independently: raw Whisper, Ollama, Kaltura and direct Rev where available. Measure the change from its own unmodified baseline. Inspect whether the same rule fixes errors across multiple sources or whether some rules are source-specific or harmful. Use genuine audio-reviewed references for conclusions about accuracy.

This may explain why our course-specific replacement file remains useful even when a high-quality human caption is the starting point.

### 8.4. Which vocabulary terms improve speech recognition?

The vocabulary list is not the same as the actual Whisper prompt. The final DJ4E run loaded 367 vocabulary terms, but only 25 fit within its prompt budget. The independent source architecture allows controlled retranscriptions of a small fixed set with alternative vocabulary priorities, or with and without a particular group of terms.

Keep the Whisper model, audio, and other decoding settings constant; retain each raw result and record the actual prompt. Compare technical identifier accuracy, ordinary word accuracy, and any unwanted bias introduced by the vocabulary. A vocabulary experiment requires another Whisper run, but replacement and segmentation experiments can reuse the fixed outputs.

### 8.5. How does caption readability compare independently of transcription?

Run alternative deterministic segmenters on an unchanged caption source. Compare cue durations, line length, caption count, reading speed, blank or overlapping cues, and semantic boundary quality. In a reviewed sample, check timing against the audio. Repeatedly rewriting presentation should never change the transcript except through explicitly selected text replacements.

This makes the CA4E segmentation work a separate, reproducible performance and accessibility experiment rather than a side effect of changing the transcription model.

### 8.6. A longitudinal study with PY4E

The upcoming PY4E development is an especially good opportunity to follow a course prospectively as new videos are recorded week by week. Instead of inferring the learning process from a completed course, we can begin with a baseline configuration and record its development through Git.

For each batch of new lectures, preserve the immediate Whisper sources, occasionally produce Ollama alternatives, and import later Kaltura/Rev captions. Use ChatGPT to review the differences and propose adjustments to the configuration, evaluate accepted rules on previously unseen videos, then publish from the preferred source. Record the time required to generate the candidates and to review the findings.

Over time, we can examine whether useful new rule discoveries per hour of new material decline, whether the replacement file stabilizes, and whether the resulting quality is maintained as the course introduces new topics. The point is not to reach zero differences between vendors; it is to determine whether a relatively small number of exploratory AI runs and human-reviewed changes can deliver lasting, transferable improvements.

### What we should measure

| Dimension | Suggested measure |
|---|---|
| Transcription fidelity | Word error rate on an audio-verified sample; technical identifier accuracy |
| Source agreement | Normalized token agreement, clearly distinguished from verified accuracy |
| Ollama contribution | Verified corrections, introduced errors, runtime, unchanged outcomes and failure rates beyond a fixed Whisper baseline |
| Reusable knowledge | Accepted rules per round, rule hit frequency, held-out improvements and false positives |
| Configuration convergence | Useful new rules or terms discovered per hour of new lecture content and per hour of model/ review time; held-out quality over the course lifecycle |
| Presentation | Cue duration, line lengths, reading speed, overlap, audio synchronization |
| Operational cost | Model run time, manual review time, and time to republish |

The most interesting result may not be which captioning system wins. It may be whether expensive generative inference can serve as an occasional teacher for a deterministic, course-specific captioning system. The Git repositories and ChatGPT-assisted analysis make that hypothesis visible, testable, and repeatable.

## 9. Conclusion

The Ollama experiment was worth doing. It established that local AI can provide useful contextual editing of technical captions, and it helped us discover corrections that we can capture in reusable vocabulary and replacement files.

The early exploration of local models was useful in its own right. It showed that a smaller model need not provide a practical speed advantage on accessible hardware. In our programming-caption workload, choosing the well-fitting, domain-relevant 30B Qwen Coder model gave us a better practical balance of quality and runtime than continuing to pursue smaller models. Instructors in other disciplines should apply the same selection principle to their own subject matter, without assuming that our specific model or performance ordering will transfer.

The final DJ4E run reinforces this conclusion: less than two hours instead of approximately thirteen, with just 0.035 percentage points difference in normalized agreement with Kaltura. The interesting result is not merely that we can stop running Ollama routinely, but that we may be able to retain much of the value of the earlier AI work in the replacement rules we developed.

The independent-source PG4E run strengthens the case for studying how that knowledge accumulates: 99.81% word-token agreement on the ten completed pairs, two unchanged outputs, and measurable overlap between the model's edits and existing rules. It also shows that we must account for unsuccessful jobs and that plausible-looking edits can conflict with the intended technical terminology. We have not yet proven that the quality gain is negligible in every course or every stage of the course lifecycle.

The practical recommendation is to use Ollama as much as it is useful while designing a course, and progressively less as the vocabulary and replacement configuration stabilizes. A mature course can usually be maintained by transcribing replacement videos and applying the accumulated rules, while keeping Ollama available for unfamiliar material. The completed CA4E and CC4E experiments provide additional observational support; the prospective PY4E study will help us test this hypothesis more rigorously, with the Git repositories preserving candidate inputs, configurations, and outcomes and ChatGPT assisting in the analysis.

Across PG4E, CA4E and CC4E, the 82 successful independent-source pairs show 99.878% pooled normalized agreement, with 36 unchanged results. CA4E and CC4E also show that the useful discoveries can survive as deterministic configuration: 16 new CA4E rules and 30 new CC4E rules, including code-verified identifiers that the LLM itself sometimes spelled incorrectly. The CC4E redeployment changed six sets of published captions while preserving the sources. The approach helps even those lectures where Ollama was intentionally skipped or failed, extending the utility of the expensive research beyond the original model outputs.

However, the bulk of our captioning effort is better spent on accurate initial transcription, a well-maintained set of course-specific substitutions, faithful handling of technical identifiers, deterministic segmentation, and validation.

We should be proud that a local, open-source-oriented captioning pipeline is in the same general ballpark as a professional captioning service. We can use the service where it is available, make small improvements to its output, and still provide a viable alternative for instructors who do not have that service.

The new architecture gives us a permanent record of candidate sources and their provenance. Git records what we learned, ChatGPT helps discover patterns across the corpus, and the production pipeline applies the accumulated knowledge without rewriting the evidence. This turns a practical captioning system into an experimental platform that can get better over time.

**Keep the Ollama feature. Run it selectively to learn. Preserve the sources, version the knowledge, and use deterministic code to publish the captions.**

## Research records

- `https://github.com/csev/pg4e-media` — commits `3009a22` and `c88aa66`; PG4E vocabulary, replacement, and prompt iterations; `fd4c955` and `06c1eea`, independent-source experiment, source hashes, duplicate results and failure accounting.
- `https://github.com/tsugiproject/tsugi-media` — commits `a7dedab` and `1acfcc6`; independent-source architecture and Ollama outcome handling.
- `https://github.com/csev/dj4e-media` — commits `dba1170` and `568f0d8`; extended Whisper/Ollama run, final Whisper-only run, and matching Kaltura tracks.
- DJ4E final command log, December 26, 2026: `tv captions --force --apply`, 97 videos, 196 rules, reported total 1:51:55.
- `https://github.com/csev/ca4e-media` — commits `3773d51` and `d5319fa`; deterministic segmentation test; `5ccf426`, `2a978e1` and `0f86e4b`, independent-source progress and completed run.
- `https://github.com/csev/cc4e-media` — commit `20dfa83`, full independent-source run with duration-policy exclusions and failure metadata.
- `https://github.com/csev/cc4e` — commit `be887af`, lecture and epilogue source code used to verify C identifier spellings.
- CA4E and CC4E configuration update bundles, December 27, 2026: `ca4e-caption-update-final.zip` and `cc4e-caption-update-final.zip`; prospective flattened-text match diagnostics.
- Instructor-provided CC4E Git working-tree status after redeployment, December 27, 2026: six modified sets of published caption files, three configuration files, no reported source modifications.
- PY4E local caption-processing experiments and development logs, December 24, 2026.
- Course configuration files: `whisper/<course>-whisper-vocabulary.txt`, `whisper/<course>-captions-replacements.txt`, and `whisper/<course>-caption-prompt.txt`.
