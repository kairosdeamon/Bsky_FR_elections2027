"""Détection de marqueurs pleins sur une capture du graphe 3D (pour cliquer précisément)."""

import io
from collections import deque

import numpy as np
from PIL import Image

BACKGROUND = np.array([15, 17, 21])


def marker_centers(png_bytes):
    array = np.asarray(Image.open(io.BytesIO(png_bytes)).convert("RGB")).astype(int)
    mask = np.abs(array - BACKGROUND).sum(axis=2) > 40
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    centers = []
    for start_y, start_x in zip(*np.nonzero(mask)):
        if visited[start_y, start_x]:
            continue
        component = []
        queue = deque([(start_x, start_y)])
        visited[start_y, start_x] = True
        while queue:
            x, y = queue.popleft()
            component.append((x, y))
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if 0 <= nx < width and 0 <= ny < height and mask[ny, nx] and not visited[ny, nx]:
                    visited[ny, nx] = True
                    queue.append((nx, ny))
        if len(component) < 20:
            continue
        xs = [point[0] for point in component]
        ys = [point[1] for point in component]
        box_width = max(xs) - min(xs) + 1
        box_height = max(ys) - min(ys) + 1
        density = len(component) / (box_width * box_height)
        if 0.4 < box_width / box_height < 2.5 and density > 0.45:
            centers.append((sum(xs) / len(xs), sum(ys) / len(ys)))
    return centers
