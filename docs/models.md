# Models

ALumenans relies on a handful of small models, and all of them run on the CPU of an ordinary laptop. Right now the app and its [language packs](design.md#language-packs) use the following models:

| Model | Used for | Needed by | Size | Hugging Face repository |
|---|---|---|---|---|
| Silero VAD | Finding where the speech of a recording [begins and ends](design.md#audio). | every study | 2 MB | `istupakov/silero-vad-onnx` |
| 3D-Speaker ERes2Net | Telling [speakers](design.md#speakers) apart. | every study | 26 MB | `csukuangfj/speaker-embedding-models` |
| GigaAM v3 CTC | [Recognizing](design.md#recognition) Russian speech. | Russian | 225 MB | `istupakov/gigaam-v3-onnx` |
| Parakeet CTC 0.6B | Recognizing English speech. | English | 638 MB | `istupakov/parakeet-ctc-0.6b-onnx` |
| GLiNER multi v2.1 | [Detecting personal data](design.md#detectors). | Russian, English | 1.17 GB | `onnx-community/gliner_multi-v2.1` |

Both speech models are the variants that are quantized to 8 bits.

All of these models run on ONNX Runtime and all are downloaded from Hugging Face. Their licenses are listed in [THIRD-PARTY-NOTICES.md](../THIRD-PARTY-NOTICES.md).

The [downloader](design.md#jobs) fetches all missing models when a study is unlocked. Each model gets a folder of its own under `models/` in the [data folder](design.md#where-the-app-keeps-its-files). You can also run the downloader from command line:

```bash
.venv/bin/python -m alumenans.models ru
```

**Note:** The Russian pack also uses the `natasha` Python package, which contains various small models inside of it (navec news embedding, slovnet NER, slovnet morphology). Those are currently part of every build and are not downloaded separately.

## Adding a model

- **Describe it as a `Model`** (`src/alumenans/models.py`): the name of its folder, and the files that it is made of, for each Hugging Face repository that they come from. A model is ready when those files are there. A language pack names its speech model in `Language.speech` and the models of a detector in the `Detector`. `models.SHARED` holds the models that every study needs.
- **It must run on ONNX Runtime.** The builds ship no other machine learning framework.
- Right now **speech models are restricted to CTC models**, because of how the app gets [alternatives](design.md#decoding-the-models-output) for a word.
- **Add it to the table above**, and to `THIRD-PARTY-NOTICES.md` with its license.
