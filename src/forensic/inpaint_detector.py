"""Especialista forense v2: detector ligero de inpainting por inconsistencia de ruido local.

Idea: el inpainting (Telea, difusión o parche) rellena una región con contenido suave cuyo ruido
residual y textura fina no coinciden con los del resto de la foto. Por bloques de B x B píxeles se
miden rasgos del residual de ruido (imagen menos su mediana 3x3), del laplaciano y del gradiente,
cada uno en escala logarítmica y RELATIVO a la mediana de la propia imagen y a su vecindario
(así un desenfoque o un redimensionado global no parecen inpainting). Un gradient boosting por
bloque, entrenado SOLO con las variantes C4 de train (bloques dentro de la máscara = positivos;
bloques fuera de la máscara y de las fotos C0 de train = negativos), da P(inpaint | bloque). El
puntaje de la imagen es la media de los 3 bloques más altos; el mapa de 64x48 sale de la grilla.

No ve etiquetas, condición ni rutas: solo los píxeles RGB.
"""
from __future__ import annotations

import base64

import cv2
import numpy as np

BLOCK = 32
FEATURES = ("res_std", "res_std_rel", "res_std_nbr", "lap", "lap_rel", "lap_nbr", "grad", "grad_rel",
            "grad_nbr", "sat_rel", "res_kurt_rel", "flat_frac")


def _blocks(a: np.ndarray, b: int) -> np.ndarray:
    h, w = a.shape[:2]
    a = a[: h - h % b, : w - w % b]
    return a.reshape(a.shape[0] // b, b, a.shape[1] // b, b).swapaxes(1, 2)


def _nbr_ratio(m: np.ndarray) -> np.ndarray:
    """log-valor del bloque menos la mediana de sus 8 vecinos (borde replicado)."""
    p = np.pad(m, 1, mode="edge")
    stack = np.stack([p[i:i + m.shape[0], j:j + m.shape[1]] for i in range(3) for j in range(3) if (i, j) != (1, 1)])
    return m - np.median(stack, 0)


def block_features(rgb: np.ndarray, block: int = BLOCK) -> tuple[np.ndarray, tuple[int, int]]:
    """Devuelve (n_bloques, len(FEATURES)) y la forma de la grilla."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    res = gray - cv2.medianBlur(gray.astype(np.uint8), 3).astype(np.float32)
    lap = cv2.Laplacian(gray, cv2.CV_32F)
    gx, gy = cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1)
    grad = np.sqrt(gx * gx + gy * gy)
    sat = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)[..., 1].astype(np.float32)
    R, L, G, S = (_blocks(x, block) for x in (res, lap, grad, sat))
    gh, gw = R.shape[:2]
    eps = 1e-3
    res_std = np.log(R.std((2, 3)) + eps)
    lap_v = np.log(L.var((2, 3)) + eps)
    grad_m = np.log(G.mean((2, 3)) + eps)
    sat_m = S.mean((2, 3))
    r2 = R.reshape(gh, gw, -1)
    mu = r2.mean(-1, keepdims=True)
    var = ((r2 - mu) ** 2).mean(-1) + eps
    kurt = np.log(((r2 - mu) ** 4).mean(-1) / var ** 2 + eps)
    flat = (np.abs(r2) < 0.5).mean(-1)
    feats = [res_std, res_std - np.median(res_std), _nbr_ratio(res_std),
             lap_v, lap_v - np.median(lap_v), _nbr_ratio(lap_v),
             grad_m, grad_m - np.median(grad_m), _nbr_ratio(grad_m),
             (sat_m - np.median(sat_m)) / 255.0, kurt - np.median(kurt), flat]
    return np.stack(feats, -1).reshape(-1, len(FEATURES)).astype(np.float32), (gh, gw)


def block_labels(mask: np.ndarray, grid: tuple[int, int], block: int = BLOCK, min_frac: float = 0.5) -> np.ndarray:
    m = _blocks((mask > 0).astype(np.float32), block).mean((2, 3))[: grid[0], : grid[1]]
    return (m >= min_frac).reshape(-1)


def image_score(probs: np.ndarray, k: int = 3) -> float:
    if probs.size == 0:
        return 0.0
    top = np.sort(probs)[-k:]
    return float(top.mean())


def mask_64x48(probs: np.ndarray, grid: tuple[int, int], thr: float = 0.5) -> tuple[str, float]:
    grid_map = probs.reshape(grid).astype(np.float32)
    small = cv2.resize(grid_map, (64, 48), interpolation=cv2.INTER_NEAREST) > thr
    enc = base64.b64encode(np.packbits(small.astype(np.uint8), axis=None).tobytes()).decode()
    return enc, float(small.mean())
