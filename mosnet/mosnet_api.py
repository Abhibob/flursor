from __future__ import annotations
import argparse
import io
import os
import tempfile
import traceback
from typing import Optional

import numpy as np
import requests
import soundfile as sf
import librosa
from fastapi import FastAPI, UploadFile, File
from fastapi.responses import JSONResponse
from pydantic import BaseModel

BACKEND = "baseline"
try:
    import tensorflow as tf
    from tensorflow.keras import layers, models
    TF_AVAILABLE = True
except Exception:
    TF_AVAILABLE = False

app = FastAPI(title="MOSNet Scoring API", version="0.1.0")

class URLIn(BaseModel):
    url: str


TARGET_SR = 16000
N_MELS = 64
SEG_LEN = 64  # frames per segment (~0.64s if hop=10ms)
HOP = 160     # 10 ms hop at 16k
NFFT = 512
WIN = 400

def load_audio_bytes(raw: bytes) -> tuple[np.ndarray, int]:
    with io.BytesIO(raw) as fh:
        try:
            y, sr = sf.read(fh, always_2d=False)
            if y.dtype.kind in ("i","u"):
                y = y.astype(np.float32) / np.iinfo(y.dtype).max
            y = np.asarray(y)
        except Exception:
            y, sr = librosa.load(fh, sr=None, mono=True)
    if y.ndim > 1:
        y = librosa.to_mono(y.T)
    if sr != TARGET_SR:
        y = librosa.resample(y, orig_sr=sr, target_sr=TARGET_SR)
        sr = TARGET_SR
    return y.astype(np.float32), sr

_mosnet_model: Optional["tf.keras.Model"] = None

def build_mosnet(n_mels=N_MELS, seg_len=SEG_LEN):
    inp = layers.Input(shape=(seg_len, n_mels, 1))
    x = layers.Conv2D(16, 3, padding="same", activation="relu")(inp)
    x = layers.MaxPool2D(pool_size=(2,2))(x)
    x = layers.Conv2D(32, 3, padding="same", activation="relu")(x)
    x = layers.MaxPool2D(pool_size=(2,2))(x)
    t_len = x.shape[1]
    f_len = x.shape[2] * x.shape[3]
    x = layers.Reshape((t_len, f_len))(x)
    x = layers.Bidirectional(layers.LSTM(64, return_sequences=False))(x)
    x = layers.Dense(32, activation="relu")(x)
    out = layers.Dense(1, activation="linear")(x)
    model = models.Model(inp, out)
    return model

def get_mosnet():
    global _mosnet_model, BACKEND
    if not TF_AVAILABLE:
        BACKEND = "baseline"
        return None
    if _mosnet_model is None:
        _mosnet_model = build_mosnet()
        w = os.environ.get("MOSNET_WEIGHTS")
        if w and os.path.exists(w):
            try:
                _mosnet_model.load_weights(w)
                BACKEND = "mosnet"
            except Exception:
                BACKEND = "baseline"
        else:
            BACKEND = "baseline"
    return _mosnet_model

def features(y: np.ndarray, sr: int) -> np.ndarray:
    S = librosa.feature.melspectrogram(y=y, sr=sr, n_mels=N_MELS, n_fft=NFFT, hop_length=HOP, win_length=WIN, power=2.0)
    Sdb = librosa.power_to_db(S, ref=np.max)
    X = Sdb.T  # (frames, mels)
    return X


def segment_stack(X: np.ndarray, seg_len: int = SEG_LEN) -> np.ndarray:
    if X.shape[0] < seg_len:
        pad = np.tile(X[-1:], (seg_len - X.shape[0], 1))
        X = np.vstack([X, pad])
    step = seg_len // 2
    segs: list[np.ndarray] = []
    for i in range(0, X.shape[0] - seg_len + 1, step):
        segs.append(X[i:i+seg_len])
    if not segs:
        segs.append(X[:seg_len])
    arr = np.stack(segs, axis=0)
    return arr[..., None].astype(np.float32)


def infer_mos(y: np.ndarray, sr: int) -> tuple[float,str]:
    X = features(y, sr)
    batch = segment_stack(X)
    model = get_mosnet()
    if TF_AVAILABLE and model is not None and BACKEND == "mosnet":
        p = model.predict(batch, verbose=0).reshape(-1)
        mos = float(np.clip(np.mean(p), 1.0, 5.0))
        return mos, "mosnet"
    rms = float(np.sqrt(np.mean(y**2)))
    zcr = float(np.mean(librosa.feature.zero_crossing_rate(y, frame_length=WIN, hop_length=HOP)))
    flat = float(np.mean(librosa.feature.spectral_flatness(y=y)))
    raw = 3.2 + 1.0*(rms*5.0) - 0.8*(flat*5.0) - 0.6*(zcr*5.0)
    mos = float(np.clip(raw, 1.0, 5.0))
    return mos, "baseline"

@app.post("/score")
def score_file(audio: UploadFile = File(None)):
    try:
        if audio is None:
            return JSONResponse({"error": "missing file 'audio'"}, status_code=400)
        raw = audio.file.read()
        y, sr = load_audio_bytes(raw)
        mos, backend = infer_mos(y, sr)
        return {"mos": mos, "backend": backend, "duration": round(len(y)/TARGET_SR, 3), "sr": TARGET_SR}
    except Exception as e:
        return JSONResponse({"error": str(e), "trace": traceback.format_exc()}, status_code=500)

@app.post("/score_url")
def score_url(body: URLIn):
    try:
        r = requests.get(body.url, timeout=15)
        r.raise_for_status()
        y, sr = load_audio_bytes(r.content)
        mos, backend = infer_mos(y, sr)
        return {"mos": mos, "backend": backend, "duration": round(len(y)/TARGET_SR, 3), "sr": TARGET_SR}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get("/health")
def health():
    m = get_mosnet()
    return {"status": "ok", "backend": BACKEND, "weights": bool(m) and BACKEND=="mosnet"}

if __name__ == "__main__":
    import uvicorn
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5008)
    args = parser.parse_args()
    uvicorn.run(app, host=args.host, port=args.port)