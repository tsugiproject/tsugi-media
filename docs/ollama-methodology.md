# Using Ollama Effectively for Course Captions

A practical methodology for Tsugi Media users  
December 2026

## 1. The goal: use AI to learn, not just to process

Ollama is an optional local large language model (LLM) cleanup step. Whisper listens to the audio and generates a transcript; Ollama reads that transcript and suggests corrections using the context of the lecture. It can be especially helpful with technical vocabulary, names, acronyms, and source-code identifiers. But it can also introduce mistakes, and inference on a full course may take many hours.

The most productive way to use Ollama is to treat it as a **discovery tool for developing reusable course-specific caption knowledge**. Run it when you have something new to learn. Analyze the edits, capture repeatable corrections in your configuration, and apply that knowledge to all appropriate caption sources without needing to run another model.

You need not have Kaltura or Rev, a powerful computer, a paid AI subscription, or a programming-intensive course to use this methodology. Begin with Whisper and a few simple replacement rules. Add Ollama or external caption sources when they offer a practical benefit.

## 2. Understand the three separate activities

Tsugi Media separates caption generation, configuration development, and publication.

```text
Video/audio
    |
 Whisper + vocabulary
    |
 caption-sources/whisper/
    |
 Optional Ollama + cleanup prompt
    |
 caption-sources/ollama/

 Kaltura import --> caption-sources/kaltura/
 Rev import -----> caption-sources/rev/

               Choose a source
                      |
          Apply replacement rules
                      |
         Repair caption segmentation
                      |
                captions/
                      |
                 Tsugi Video
```

Keep the original caption sources separate from the published files. Do not edit preserved sources to add replacement rules or change line breaks. An Ollama source is tied to the exact Whisper source used to produce it. Kaltura and Rev may refer to the same underlying service; do not treat the same delivered caption as independent evidence.

A typical course directory contains:

```text
mycourse-media/
    media.env
    media.yaml
    week01/01-intro.m4v
    caption-sources/
        whisper/week01/01-intro.srt
        ollama/week01/01-intro.srt
        kaltura/week01/01-intro.srt
        rev/week01/01-intro.srt
    captions/
        week01/01-intro.srt
        week01/01-intro.vtt
        week01/01-intro.txt
    whisper/
        mycourse-whisper-vocabulary.txt
        mycourse-captions-replacements.txt
        mycourse-caption-prompt.txt
```

Not every source needs to exist. The generated SRT/VTT/TXT files may vary by source. Tsugi Video uses the published WebVTT under `captions/`, not the candidate files.

### The three configuration files

| File | Purpose | When a new model run is needed |
|---|---|---|
| Whisper vocabulary | Bias speech recognition toward important course terms | On the videos for which you want to test the new vocabulary |
| Caption replacements | Deterministic corrections after selecting a source | Never for the replacement itself |
| Ollama cleanup prompt | Guide the optional transcript editor | Only when you want to generate new Ollama candidates |

Changing vocabulary does not retroactively change an existing Whisper source. Changing the cleanup prompt does not alter an existing Ollama source. Changing replacement rules can immediately improve derived captions from any suitable preserved source.

### Four workflows

#### Workflow 1: developing a course with Ollama

![Course development flow: vocabulary and replacements inform Whisper; Ollama edits the transcript; ChatGPT reviews the edits and proposes new vocabulary and replacements; the selected caption source and new replacement rules feed the deterministic patch; the improved configuration feeds the next iteration.](images/ollama-course-development.png)

During course development, use Ollama to discover recognition mistakes and ChatGPT (or a human reviewer) to identify safe, reusable corrections. The updated vocabulary informs future Whisper runs. The updated replacements can immediately be applied to the selected existing caption source. The feedback arrow represents a versioned improvement to the course configuration, not a modification of the original caption sources.

#### Workflow 2: maintaining a mature course

![Routine production flow: accumulated vocabulary informs Whisper, the replacement rules feed the deterministic patch, and the patch produces final captions without an Ollama pass.](images/ollama-routine-production.png)

Once the vocabulary and replacements are well tuned, generate Whisper captions for new or updated videos and apply the accumulated replacements. Ollama is no longer a necessary production step. Existing source captions can also be republished using the new rules without retranscribing.

#### Workflow 3: producing captions with Whisper and Rev

![Parallel production flow: Whisper and the current configuration provide immediate production captions; a later Rev transcript is analyzed with ChatGPT to develop new vocabulary and replacements; the Rev source and new rules feed a deterministic patch, and the improved configuration returns to the Whisper workflow.](images/whisper-rev-production.png)

Where Rev is available, publish patched Whisper captions as soon as practical. Submit the video for captioning independently (for example, through Kaltura when the institution provides that service). When the Rev captions arrive, preserve them as received, compare them with the corresponding Whisper captions, and use the differences to identify potential vocabulary and replacement improvements. Verify those candidates against the course material and, when needed, the audio.

Apply the reviewed replacement configuration to the selected Rev source to produce a revised publication, and feed the improved configuration into future Whisper runs. This permits continuous improvement without running Ollama routinely. If Rev is delivered by Kaltura, distinguish that track from an automatic Kaltura caption. The choice of source should depend on provenance, the quality of the transcript and the accessibility requirements of the course.

In the first three workflows, the Tsugi Media patch represents applying deterministic replacements and repairing caption segmentation. Only the derived publication changes; preserve the original sources and record the configuration revisions in Git.

#### Workflow 4: publishing and generating captions in Tsugi Video

![Tsugi Video caption production: prepared WebVTT captions are used as supplied. Otherwise, the server extracts audio from the video, runs Whisper using the course vocabulary where supported, and applies course replacement rules. Both paths produce the published WebVTT caption track served alongside the HLS video.](images/tsugi-video-caption-pipeline.png)

Tsugi Video supports both a fully prepared course and a simpler server-side workflow. For a course uploaded with final WebVTT captions from Tsugi Media (including captions derived from Whisper, Ollama, or Rev), Tsugi Video uses the prepared file as supplied. It does not run Whisper or apply the replacement rules again.

If captions are enabled and no prepared caption file is available, the server extracts audio, runs Whisper, and applies the supplied course replacement rules to the resulting WebVTT text without changing the cue timings. The course vocabulary can be passed as a Whisper prompt when the installed Whisper CLI supports it. No Ollama pass is necessary on the production server. This lets instructors begin with automatic server-side captions while retaining the option to refine the course configuration and produce better captions offline.

A later upload or collection scan can replace the published captions for a video owned by that collection without re-encoding the video. The production server is therefore a deployment destination, not the research repository: retain caption sources and configuration history in the Tsugi Media Git repository, and deploy only the selected final captions. See the [Tsugi Video repository](https://github.com/tsugiproject/tsugi-video/tree/aa1e6ae) for the documented media import and worker behavior.

## 3. Prepare a course and a baseline

Install Tsugi Media using the project's [README](https://github.com/tsugiproject/tsugi-media) and [collection walkthrough](https://github.com/tsugiproject/tsugi-media/blob/main/docs/folders.md). Install and start Ollama separately if you elect to use it; Tsugi Media does not start the service or download its models for you.

From the collection directory:

```bash
source ./media.env
tv check
tv captions status
```

Add a short `course_hint` in `media.yaml` that identifies the subject, instructor, and important context. For example:

```yaml
course_hint: Introduction to Python, PY4E, Dr. Chuck
caption_cleanup: mycourse-caption-prompt.txt
```

Create an initial vocabulary, one term per line. Put the most important and frequently misrecognized terms first. The Whisper prompt has a length budget; terms at the end of a long list may be omitted from the actual Whisper prompt. Review the logged counts. The full vocabulary can still be used as reference material for Ollama.

Start with a short replacement list. Use the syntax `incorrect => correct`, with no tabs. Prefer literal, case-sensitive, contextual phrases. Add a cleanup prompt that emphasizes fidelity rather than fluency; Tsugi Media also has a generic prompt if none is specified.

Record the configuration in Git before the first run. Keep large media masters in your normal media storage rather than the caption repository. Do not commit credentials, private video material, or caption text that you are not authorized to share. Private repositories work just as well as public ones.

## 4. Generate the original Whisper captions

For a new course, or for missing/new video sources in an existing course:

```bash
tv captions whisper
tv captions whisper --apply
```

The first command is a preview; the second runs Whisper. This writes raw sources under `caption-sources/whisper/` without running Ollama, applying publication replacements, or publishing captions.

For a test on just one video:

```bash
tv captions whisper --only week01/01-intro.m4v --apply
```

Use `--force` deliberately if you want to regenerate an existing source (for example, after changing the Whisper vocabulary or replacing audio). Commit or otherwise version the prior source first. A course-wide forced run is usually not needed.

Before continuing, publish usable initial captions if students are waiting:

```bash
tv captions adopt
tv captions adopt --apply
```

Review the reported source choice. The default precedence for new publications is Rev, Kaltura, Ollama, then Whisper. See Section 8 for explicitly changing that preference or republishing existing files. If Whisper is the only source, the result is a Whisper-based caption with your replacement and segmentation configuration.

## 5. Run Ollama on representative material

The purpose of an exploratory run is to find problems that your ordinary process does not yet handle. Choose a small, diverse sample first: a typical lecture, a terminology-heavy lecture, and a live demonstration or unfamiliar topic.

In `media.env`, enable Ollama for this collection. For example:

```bash
export OLLAMA_URL=http://localhost:11434
export OLLAMA_MODEL=qwen3-coder:30b
export OLLAMA_PROMPT="$MEDIA_ROOT/whisper/mycourse-caption-prompt.txt"
```

The model name is an example from our experiments, not a requirement or a universal best choice. Use an installed model that fits your machine's memory and performs reliably with the caption format. A smaller model and shorter representative clips may make experimentation much faster. Start with the generic cleanup prompt if you do not yet have a course-specific one; either the named prompt or `caption_cleanup` can select a collection prompt.

Reload the environment and preview a selected run:

```bash
source ./media.env
tv captions ollama --only week01/01-intro.m4v
tv captions ollama --only week01/01-intro.m4v --apply
```

The `--only` option can be repeated for multiple relative video paths. If the sample proves worth expanding, run the course's eligible remaining videos:

```bash
tv captions ollama --apply
tv captions status
```

The current implementation uses the original Whisper source, the editing prompt, and reference vocabulary and replacements. It does not apply publication-time replacements yet. It records the Ollama result separately and preserves timings and caption sequence. It also records successful outputs that are identical to Whisper: **no changes are a valid result.**

### Handle long lectures and failures

The implementation at the time of writing excludes videos lasting 25 minutes or longer. Context-window limits, malformed or truncated output, or the wrong number of caption IDs may also prevent a successful output. A run that has no Ollama candidate is not evidence that the transcription was poor.

Examine `ollama_status`, `ollama_failed_reason`, and `ollama_failed_whisper_sha256` in `media.yaml`. An excluded video and an attempted model failure should be counted separately. Do not repeatedly retry every failure. A new Whisper hash enables a new attempt; a deliberate `--force` can retry a selected file if you have changed the model, prompt, or another relevant setting. Check that any older preserved Ollama result is linked to the current Whisper source, especially after a failed forced run.

For long lectures, simply use Whisper and your replacement configuration, or an available external source. The replacement rules learned from shorter videos can still apply.

## 6. Learn from the results using Git and a reviewer

Commit the preserved sources (and their metadata) as a distinct checkpoint. Inspect the actual differences in a representative successful pair:

```bash
diff -u caption-sources/whisper/week01/01-intro.txt \
        caption-sources/ollama/week01/01-intro.txt
```

A nonzero exit status from `diff` means differences were found, not that inference failed. Compare the SRT files if you need the original caption positions and timing. Compare flattened text for word-level analysis so that line wrapping does not dominate the results. Compare against Kaltura or Rev if you have them, but remember that neither source is automatically ground truth.

For each proposed edit, ask:

1. Is the original wording actually wrong? Listen to the audio when the answer is uncertain.
2. Does the correction match the course material, code, slides, textbook, or proper names?
3. Is this a repeated recognition error or a one-off context-dependent change?
4. Could a deterministic rule safely fix it in other lectures and in other sources?
5. Does an existing rule already accomplish the same thing?

You may do this manually, or use ChatGPT or another capable assistant to help analyze the repository, including the course's source code where available. If using an external assistant, share only authorized materials, redact student/private information and use an approved workflow. The local Ollama step itself does not require sending transcripts to a remote AI service when using a locally hosted model.

### Copyable prompt for the analysis assistant

```text
Review my Tsugi Media course's latest versioned caption sources.

Compare raw Whisper and its matching Ollama candidates; compare
Kaltura/Rev where available. Verify that the pairs use the same
Whisper input. Separate identical outputs, failures, and exclusions.

Find recurring recognition mistakes, changes already covered by
replacements, useful new rules, and possible incorrect Ollama edits.
Ignore segmentation differences for word comparisons. Report edit
counts and agreement separately from audio-verified accuracy.

Check candidate rules across all raw source tracks, including videos
without Ollama outputs. Consult course slides or source code if
available. Do not assume that the LLM or vendor caption is correct.

Update my course-specific Whisper vocabulary, caption replacements,
and Ollama prompt. Prioritize vocabulary within Whisper's prompt
budget. Keep all existing good rules; add conservative whole-word or
phrase matches. Do not globally replace ambiguous ordinary words,
change numeric values, or invent code.

Report old/new rule and vocabulary counts, examples, candidate match
counts, and uncertain changes. Return a ZIP containing only the three
updated configuration files, with their existing paths under whisper/.
Do not change any raw caption source or published caption directly.
```

Git is the course's memory. A useful rule should survive changes in the assistant, model, hardware, and semester. Review the proposed files before installing them, and keep a separate set of representative lectures out of the discovery process for validation when practical.

## 7. Turn discoveries into safe replacement rules

Some technical terms are straightforward:

```text
Kernigan => Kernighan
exclusivore => exclusive or
CMOS knot => CMOS NOT
PyList new => pylist_new
```

These are examples from particular courses, not a universal list to copy into every course.

Other changes require context. Never globally replace `knot` with `NOT` if the course might discuss a 15-knot headwind. Do not globally replace `Watt` with `WAT` where watts are real electrical units. In programming lectures, preserve exact casing and distinctions between related functions and implementations, such as `pydict_find` versus `p1dict_find`.

Reject edits that reconstruct missing code, modernize historical examples, alter numbers or dates based on plausibility, remove repetitions, or correct the instructor's deliberately incorrect statement. If the model cannot be trusted for a particular contextual change, leave the rule out and manually correct only after verifying the audio.

Replacements are evaluated on the chosen published source. They can match across line breaks and, within the supported gap limit, across adjacent captions. Prefer longer, specific phrases where needed. Test changes on all relevant sources for unintended matches. The new rules should fix recognition errors, not merely make the text look more polished.

## 8. Redeploy without repeating the expensive work

After reviewing replacement changes, you have two choices.

**For an additive change to the already published captions:**

```bash
tv replace
tv replace --apply
```

This is useful when adding a safe rule and keeping the current published source choice. It changes only derived caption files and repairs segmentation; it does not regenerate the sources or repeat inference. Preview and inspect the Git diff.

**To rebuild from the preserved original sources:**

Use adoption with `--force` when you remove or change rules, want to remove a prior publication transformation, or want to switch which source is authoritative.

For mature courses where verified external captions are preferred, with Whisper as a fallback and no routine use of Ollama, set:

```yaml
caption_precedence: rev, kaltura, whisper
```

For a course without external captions that prefers the tuned Whisper pipeline:

```yaml
caption_precedence: whisper
```

If you want to keep using reviewed Ollama candidates when available, include `ollama` in the desired precedence. Commenting out the Ollama generation configuration alone does not automatically remove already saved Ollama candidates from the default adoption order.

Preview a rebuilt publication and then apply it:

```bash
tv captions adopt --force
tv captions adopt --force --apply
```

For a single controlled comparison or explicit override:

```bash
tv captions adopt --source whisper --force --only week01/01-intro.m4v --apply
```

An explicit `--source` does not fall back to any other source if it is missing. Without `--force`, adoption generally keeps a previously published caption when its selected source hash still matches; editing only the replacement file does not change that hash. Force adoption is therefore useful for a clean rebuild. A forced course-wide rebuild may also change the chosen source; preview first, preserve any manually edited captions, and scope the command if necessary.

If your process includes external captions, place Rev files in the matching paths under `caption-sources/rev/`; use `tv kaltura --apply` for configured Kaltura downloads. Review the provenance and quality rather than assuming an automatic Kaltura track is a human Rev track.

Validate the published files: correct media version, readable cue durations and line lengths, valid timestamps, no lost words, consistent ordering, and accurate technical terms. Use `tv check`, Git diffs and spot-check playback against the audio. Commit the configuration and changed published captions, with the pristine sources left intact. Upload or update the collection in Tsugi Video using your normal publication workflow.

## 9. When should you stop running Ollama?

The answer depends on the course lifecycle and the rate at which you are discovering useful corrections.

| Stage | Recommended workflow |
|---|---|
| New course or new subject area | Run a representative sample; expand to more videos when new discoveries justify the cost. |
| Course under active development | Transcribe new material immediately. Use Ollama selectively as unfamiliar terminology appears. |
| Mature course | Use Whisper and learned rules (or preferred reviewed external sources). Usually omit Ollama generation. |
| Major change in speaker, terminology, model or recording conditions | Reintroduce a limited exploratory run and test the results. |

Track simple measures after each iteration:

- Number of eligible, successful, unchanged, excluded and failed outputs.
- Useful new rule candidates after rejecting ambiguous or unsafe changes.
- Occurrences those rules match elsewhere, including in unseen lectures if possible.
- Audio-verified corrections and unintended changes on a representative sample.
- Time and review effort required, and the usefulness of corrections not captured by existing rules.

If successive representative batches are mostly unchanged, rules already cover the useful edits, reviewed captions are sufficiently accurate, and new rule discoveries do not justify the effort, stop routine Ollama inference. There is no universal numerical threshold; a rare error in an important technical term can matter more than many punctuation changes. Review caption quality against your learners' accessibility needs and any applicable institutional requirements.

To disable routine generation, comment out the model configuration in `media.env`, then run `unset OLLAMA_MODEL` in the current shell (or open a fresh shell and source the new configuration). Use explicit Whisper and adoption commands instead of an all-passes forced rebuild. Retain the model configuration, prompt and historical Ollama sources for future research; use an appropriate adoption precedence so that old unreviewed Ollama candidates do not silently become the preferred source.

## 10. Why we recommend this approach

The December 2026 experiments across PG4E, CA4E and CC4E produced 82 successful independent Whisper/Ollama source pairs. Of those, 36 were completely unchanged; pooled normalized word agreement was about 99.878%. These are measures of agreement, not proof of accuracy. The courses differ in subject, configuration maturity and selection; CC4E also excluded long lectures and had failed inference attempts.

The experiments nevertheless found useful technical corrections and errors introduced by the LLM. The refinements were retained in the course configuration: 16 new CA4E rules, 30 new CC4E rules, with prospective matches beyond the original successful Ollama sources. After CC4E redeployment, six published video caption sets changed without any reported modification to the independent sources.

See the companion `ollama-research.md` for the experimental details and limitations. Commands and configuration examples in this guide were checked against the Tsugi Media source and README at commit `daaaa3d` on December 27, 2026; consult your installed version's help if its behavior differs.

**The best use of Ollama may be to run it just often enough to make running it again unnecessary.**

Use AI to discover the mistakes. Use Git to remember what you learned. Use deterministic code to apply it.
