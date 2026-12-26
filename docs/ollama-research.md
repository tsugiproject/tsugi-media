# Ollama Caption Cleanup Research

**Tsugi Media — December 24–26, 2026**

## Executive summary

We experimented with a second, local large language model (LLM) pass over the captions produced by Whisper. Our goal was to produce high-quality captions for technical courses, comparable to or better than captions obtained through Kaltura and Rev, without requiring a paid captioning service.

The experiment worked. Ollama can correct genuine transcription errors, especially technical terms that are difficult for Whisper. But the improvement is modest relative to the cost and complexity of running an LLM over every caption of every video. Much of what we wanted the LLM to do can instead be accomplished by improving Whisper's vocabulary, maintaining a course-specific replacement file, and using deterministic caption segmentation.

The final DJ4E experiment makes the trade-off particularly clear. Across 97 matching videos, the two local pipelines agree on 98.31% of normalized word tokens. Agreement with the same Kaltura captions is 94.53% with Ollama and 94.50% without Ollama. The final run took 1 hour 51 minutes 55 seconds, compared with approximately 13 hours for the earlier run, and applied deterministic replacements to 364 caption lines.

Perhaps the most interesting result is that the expensive Ollama experiments helped us **develop better replacements**. The final Whisper-only run benefited from the accumulated knowledge of the earlier experiments. The AI's work was not wasted; its value can persist in the course configuration even when the model is no longer run on each video. This is a knowledge-transfer hypothesis supported by our engineering workflow, not an isolated measurement of how much each Ollama-suggested rule contributed.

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

We tested local Qwen models, including `qwen3-coder:30b` and `qwen3:8b`, on a MacBook Pro with an M1 chip and 32 GB of memory. The larger model was able to perform the work locally. It was also slow enough that a whole-course run became a significant computational undertaking.

The LLM prompt evolved toward editing numbered caption text rather than freely regenerating a WebVTT or SRT file. The important constraint was that the model should edit words, not change the timing or structure of the captions. It should not rewrite the lecture, improve the instructor's explanations, or silently correct intentional programming mistakes.

Each course maintained its own vocabulary, replacements, and LLM prompt. We used Git to inspect changes to the resulting SRT, VTT, and text files, and to iteratively improve the course-specific configuration.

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

This is the architecture we intend to use going forward; it is not a claim that every source adapter, command, or provenance field is already implemented. Kaltura may itself deliver Rev captions; its delivery mechanism and the captioning provider should be recorded separately when known, rather than treating the same track as two independent observations.

The source collections belong under a clearly identifiable directory hierarchy, such as `caption-sources/`, with one collection per source and matching video-relative paths. The published captions remain in `captions/`. The source files can be updated when we explicitly regenerate or re-download a source, but publication must not modify them. Git retains earlier revisions. Missing sources should remain missing rather than being filled silently from another candidate.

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

The Git comparisons include changes in Whisper input configuration and other caption processing, so they cannot isolate the exact marginal accuracy gain of Ollama. We have not established a numerical percentage of Ollama corrections that could be replaced by rules, nor that the local pipeline beats human Rev captions on accuracy. The observed recurrence of technical errors and the cost of local cleanup support our operational decision, rather than a universal statistical claim.

A future controlled experiment could freeze one set of Whisper captions, apply the same deterministic replacements to two copies, enable Ollama in only one branch, and manually verify the changed words against the audio. This would measure the genuine incremental corrections, introduced errors, and runtime of the Ollama pass. To test the knowledge-transfer hypothesis separately, we could also compare the original replacement file with the learned replacement file on a held-out set of videos, keeping the raw Whisper output fixed and manually verifying the changes. This would help quantify the lasting value of model-assisted rule development.

## 8. Research questions enabled by the new architecture

The original experiments suggest a useful operational decision, but the independent source collections make much more rigorous experiments possible. These are future research questions, not results that have already been established.

### 8.1. What is the marginal benefit of Ollama?

For a fixed raw Whisper source, create two candidate publications: one from Whisper and one from its Ollama-edited counterpart. Apply exactly the same version of the deterministic replacements and segmentation to both. Measure the resulting differences, the runtime of the Ollama stage, and the number of genuine corrections and introduced errors after review against audio.

This isolates Ollama's incremental contribution far better than comparing two end-to-end runs with different vocabulary and replacement configurations.

### 8.2. Can Ollama be used only a few times to learn the course?

Compare the initial configuration with each subsequent learned configuration, holding a set of pristine Whisper inputs fixed. Track accepted new rules, rejected or unsafe candidates, distinct rule hits, corrected and incorrectly changed terms, and remaining errors per hour of material. Compare an Ollama-assisted discovery process with a process that learns from Whisper/Kaltura comparisons alone, with comparable review effort.

The hypothesis is that early exploratory Ollama runs on representative material will yield many reusable corrections, while subsequent rounds yield fewer. If that is true, we can stop routinely running Ollama when its incremental discoveries become small relative to its cost. It may still be useful when a new lecture introduces unfamiliar terminology, or when a course is substantially revised.

To avoid overfitting to captions we have already inspected, reserve a set of representative videos whose captions were not used to develop the rules. Evaluate learned replacements on those held-out videos. A genuinely reusable rule should improve unseen material without introducing disproportionate errors.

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
| Ollama contribution | Verified corrections, introduced errors, and runtime beyond a fixed Whisper baseline |
| Reusable knowledge | Accepted rules per round, rule hit frequency, held-out improvements and false positives |
| Configuration convergence | Useful new rules or terms discovered per hour of new lecture content |
| Presentation | Cue duration, line lengths, reading speed, overlap, audio synchronization |
| Operational cost | Model run time, manual review time, and time to republish |

The most interesting result may not be which captioning system wins. It may be whether expensive generative inference can serve as an occasional teacher for a deterministic, course-specific captioning system. The Git repositories and ChatGPT-assisted analysis make that hypothesis visible, testable, and repeatable.

## 9. Conclusion

The Ollama experiment was worth doing. It established that local AI can provide useful contextual editing of technical captions, and it helped us discover corrections that we can capture in reusable vocabulary and replacement files.

The final DJ4E run reinforces this conclusion: less than two hours instead of approximately thirteen, with just 0.035 percentage points difference in normalized agreement with Kaltura. The interesting result is not merely that we can stop running Ollama routinely, but that we may be able to retain much of the value of the earlier AI work in the replacement rules we developed.

However, the bulk of our captioning effort is better spent on accurate initial transcription, a well-maintained set of course-specific substitutions, faithful handling of technical identifiers, deterministic segmentation, and validation.

We should be proud that a local, open-source-oriented captioning pipeline is in the same general ballpark as a professional captioning service. We can use the service where it is available, make small improvements to its output, and still provide a viable alternative for instructors who do not have that service.

The new architecture gives us a permanent record of candidate sources and their provenance. Git records what we learned, ChatGPT helps discover patterns across the corpus, and the production pipeline applies the accumulated knowledge without rewriting the evidence. This turns a practical captioning system into an experimental platform that can get better over time.

**Keep the Ollama feature. Run it selectively to learn. Preserve the sources, version the knowledge, and use deterministic code to publish the captions.**

## Research records

- `https://github.com/csev/pg4e-media` — commits `3009a22` and `c88aa66`; PG4E vocabulary, replacement, and prompt iterations.
- `https://github.com/csev/dj4e-media` — commits `dba1170` and `568f0d8`; extended Whisper/Ollama run, final Whisper-only run, and matching Kaltura tracks.
- DJ4E final command log, December 26, 2026: `tv captions --force --apply`, 97 videos, 196 rules, reported total 1:51:55.
- `https://github.com/csev/ca4e-media` — commits `3773d51` and `d5319fa`; deterministic segmentation test.
- PY4E local caption-processing experiments and development logs, December 24, 2026.
- Course configuration files: `whisper/<course>-whisper-vocabulary.txt`, `whisper/<course>-captions-replacements.txt`, and `whisper/<course>-caption-prompt.txt`.
