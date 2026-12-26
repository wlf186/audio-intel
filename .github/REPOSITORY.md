# GitHub repository presentation

## About

Suggested description for `wlf186/audio-intel` (English, matching the default README)

> Self-hosted Qwen3-ASR and Qwen3-TTS for Windows and Linux. Transcribe meetings and videos, export illustrated notes, clone voices and make offline audiobooks with a local Web UI and OpenAI-compatible audio API.

Topics

```text
asr audiobook cuda fastapi forced-alignment offline-first ollama openai-compatible qwen3-asr qwen3-tts self-hosted speaker-diarization speech-to-text text-to-speech tts video-transcription voice-cloning voiceprint
```

Use the [1280 × 640 social preview](../docs/assets/readme/social-preview.png). Keep the website field empty until a public deployment or documentation site exists. The preview and About settings on GitHub are separate from the files in this checkout. When publication is authorized, review the live topic list for concurrent changes, replace the legacy `transcript-optimization` topic with `audiobook`, upload the image, and verify the description, topics and rendered link preview.

## Reproducing the screenshots

Use an isolated, disposable checkout with the project API runtime, frontend dependencies, a production UI build, Playwright Chromium and CJK fonts. Use a free loopback port. The capture submits six synthetic jobs across two languages. Never target a personal workspace. Video screens use a simulated API response. The offline reader uses the project HTML exporter with a fictional story, original slide art and silent audio.

From that checkout on Linux, with no inherited deployment directory or credential overrides, run

```bash
export AUDIO_INTEL_LOAD_ENV=0 AUDIO_INTEL_MOCK_MODE=1
export AUDIO_INTEL_HOST=127.0.0.1 AUDIO_INTEL_PORT=20910
export AUDIO_INTEL_CAPTURE_BASE_URL=http://127.0.0.1:20910
./service.sh start all && (
  trap './service.sh stop all' EXIT
  node scripts/capture_readme_assets.mjs
)
```

Review the English and Chinese pages at desktop and 390 px widths. Check labels, unclipped text, working navigation, consent and privacy wording, and captions identifying demo content. Retain only reviewed images. Each WebP must stay below 500,000 bytes and the share PNG below 1,000,000 bytes. The bilingual Swagger screen is shared. Remove the disposable workspace once the selected files have been saved. See [clean-checkout validation](../CONTRIBUTING.md#clean-checkout-validation).

## Updating and checking public images

The two READMEs display the logo and screenshots through a commit-pinned jsDelivr Gcore URL. GitHub can proxy these requests through Camo. Each screenshot links to its original in Git. For offline viewing, extract the source ZIP and open `docs/assets/readme/index.html`. The gallery uses only the local WebPs.

1. Commit the reviewed originals first. After that commit is available on a public branch of this repository, run `python scripts/update_readme_images.py FULL_COMMIT_SHA` from a checkout containing that commit. The tool compares each file to the commit before writing either README or the SHA-256 manifest. Include both commits in the same delivery. No CDN URL or asset should depend on an unpublished commit.
2. Run `.runtime/api/bin/python -m pytest -q tests/test_documentation.py` for offline checks. After installing the locked frontend packages and Chromium, run `node scripts/check_readme_images.mjs --preview` to test the local pages and offline gallery. Set `PYTHON` if using a different interpreter with markdown-it-py. Preview skips badges, which use GitHub's proxy on the public site.
3. After the update reaches main, run `node scripts/check_readme_images.mjs` to check the actual public pages anonymously, including badges, the expanded screenshots, original links, desktop and 390 px layouts. Both modes block GitHub Raw in the page, reject CDN redirects and compare delivered bytes with local originals. Live mode also checks the originals served from main.

The independent **Public README images** workflow runs on relevant main pushes and published releases. It checks the current homepage even when a release uses an older tag. Failures are reported separately from the Linux and Windows release gates. If an image fails, compare the reported URL with its Git original and the local gallery before replacing any artwork.

## Measuring reach

Save a private baseline from [repository traffic](https://github.com/wlf186/audio-intel/graphs/traffic) immediately before publishing. Record the public commit, settings update and any outreach dates. Review weekly for four weeks, using comparable, completed UTC periods. Record views, unique visitors, popular paths and referrers when available, star and fork totals, new external issues, clones and CI activity. Keep the aggregate traffic data outside the public repository.

Compare two non-overlapping 14-day windows with the baseline. Use each window’s own unique count to avoid counting repeat visitors twice. Treat clones as a separate signal because automation can fetch the repository. GitHub traffic cannot establish installs, retention or active use. No application telemetry is needed.
