from fastapi import FastAPI, APIRouter, UploadFile, File, Form, HTTPException, Request
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict
from typing import List, Optional, Dict, Any, Tuple
import uuid
from datetime import datetime, timezone
import numpy as np
import tifffile
from io import BytesIO
from skimage import filters
from sklearn.cluster import KMeans

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

# ======================
# Logging
# ======================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# ======================
# MongoDB (optional)
# ======================
mongo_url = os.environ.get("MONGO_URL")
db_name = os.environ.get("DB_NAME")
client: Optional[AsyncIOMotorClient] = None
db = None

if mongo_url and db_name:
    try:
        # Short server selection timeout so a missing DB doesn't brick the API
        client = AsyncIOMotorClient(mongo_url, serverSelectionTimeoutMS=2000)
        db = client[db_name]
        logger.info("MongoDB configured (persistence enabled).")
    except Exception as e:
        logger.warning(f"MongoDB init failed; running without persistence. Reason: {e}")
        client = None
        db = None
else:
    logger.info("MongoDB env not set; running without persistence (MONGO_URL/DB_NAME missing).")

# ======================
# App / Router
# ======================
app = FastAPI()
api_router = APIRouter(prefix="/api")

# ======================
# Models
# ======================
class AnalysisResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    pearson_r: float
    pearson_mode: str = "union_fg"
    pearson_n: int = 0

    manders_m1: float
    manders_m2: float
    fraction_coloc_red: float
    fraction_coloc_green: float

    enrichment_green_at_R: float = 0.0
    enrichment_red_at_G: float = 0.0

    threshold_red: float
    threshold_green: float
    threshold_method: str

    n_red_fg: int
    n_green_fg: int
    n_coloc: int


class VanSteenselResult(BaseModel):
    shifts: List[int]
    correlations: List[float]
    best_shift: int
    best_correlation: float


# ======================
# Helpers
# ======================
DEFAULT_RNG_SEED = int(os.environ.get("RNG_SEED", "42"))


def load_tiff_stack(raw_bytes: bytes, channel_hint: Optional[str] = None) -> np.ndarray:
    """Load a TIFF stack from raw bytes.

    Supports:
      - 2D grayscale: (Y, X) -> (1, Y, X)
      - 3D grayscale: (Z, Y, X)
      - 2D RGB/RGBA: (Y, X, C) -> extracts channel -> (1, Y, X)
      - 3D RGB/RGBA: (Z, Y, X, C) -> extracts channel -> (Z, Y, X)
    """
    with BytesIO(raw_bytes) as bio:
        stack = tifffile.imread(bio)

    logger.info(f"Loaded TIFF shape: {stack.shape}, dtype: {stack.dtype}")

    if stack.ndim == 2:
        stack = stack[np.newaxis, ...]
    elif stack.ndim == 3:
        # Could be (Z, Y, X) grayscale OR (Y, X, C) single RGB image
        if stack.shape[-1] in (3, 4):
            # (Y, X, C)
            if channel_hint == "red":
                stack = stack[..., 0]
            elif channel_hint == "green":
                stack = stack[..., 1]
            else:
                stack = 0.299 * stack[..., 0] + 0.587 * stack[..., 1] + 0.114 * stack[..., 2]
            stack = stack[np.newaxis, ...]
    elif stack.ndim == 4:
        # (Z, Y, X, C) RGB stack
        if stack.shape[-1] in (3, 4):
            if channel_hint == "red":
                stack = stack[..., 0]
                logger.info(f"Extracted RED channel, new shape: {stack.shape}")
            elif channel_hint == "green":
                stack = stack[..., 1]
                logger.info(f"Extracted GREEN channel, new shape: {stack.shape}")
            else:
                stack = 0.299 * stack[..., 0] + 0.587 * stack[..., 1] + 0.114 * stack[..., 2]
                logger.info(f"Converted RGB to grayscale, new shape: {stack.shape}")

    return stack.astype(np.float32)


def normalize_stack(stack: np.ndarray) -> np.ndarray:
    """Normalize stack to 0..1 range (float32)."""
    stack = stack.astype(np.float32, copy=False)
    min_val = float(np.min(stack))
    max_val = float(np.max(stack))
    if max_val > min_val:
        return (stack - min_val) / (max_val - min_val)
    return np.zeros_like(stack, dtype=np.float32)


def compute_threshold(
    data: np.ndarray,
    method: str = "otsu",
    percentile: float = 75.0,
    kmeans_samples: int = 10000,
    rng_seed: int = DEFAULT_RNG_SEED,
) -> float:
    """Compute threshold using various methods (data assumed 0..1)."""
    flat = data.ravel().astype(np.float32, copy=False)
    method = (method or "otsu").lower()

    if method == "otsu":
        return float(filters.threshold_otsu(flat))
    if method == "percentile":
        return float(np.percentile(flat, percentile))
    if method == "kmeans":
        rng = np.random.default_rng(rng_seed)
        if flat.size > kmeans_samples:
            idx = rng.choice(flat.size, kmeans_samples, replace=False)
            samples = flat[idx].reshape(-1, 1)
        else:
            samples = flat.reshape(-1, 1)

        kmeans = KMeans(n_clusters=2, random_state=rng_seed, n_init=10)
        kmeans.fit(samples)
        centers = sorted(kmeans.cluster_centers_.flatten().tolist())
        return float((centers[0] + centers[1]) / 2.0)

    return float(filters.threshold_otsu(flat))


def compute_costes_threshold(red: np.ndarray, green: np.ndarray, max_iterations: int = 256) -> Tuple[float, float]:
    """Compute a Costes-like coupled threshold (simplified, fast)."""
    red_flat = red.ravel().astype(np.float64, copy=False)
    green_flat = green.ravel().astype(np.float64, copy=False)

    r_min, r_max = float(red_flat.min()), float(red_flat.max())
    g_min, g_max = float(green_flat.min()), float(green_flat.max())

    if r_max == r_min or g_max == g_min:
        logger.warning("Costes: constant image detected; using median threshold.")
        return float(np.median(red_flat)), float(np.median(green_flat))

    mask_nonzero = (red_flat > r_min) | (green_flat > g_min)
    if int(mask_nonzero.sum()) < 100:
        logger.warning("Costes: too few non-zero pixels; using Otsu thresholds.")
        return float(filters.threshold_otsu(red_flat)), float(filters.threshold_otsu(green_flat))

    r_nz = red_flat[mask_nonzero]
    g_nz = green_flat[mask_nonzero]

    r_std = float(r_nz.std())
    g_std = float(g_nz.std())
    if r_std == 0.0 or g_std == 0.0:
        logger.warning("Costes: zero-variance in one channel; using Otsu thresholds.")
        return float(filters.threshold_otsu(red_flat)), float(filters.threshold_otsu(green_flat))

    pearson_r = float(np.corrcoef(r_nz, g_nz)[0, 1])
    slope = pearson_r * (g_std / r_std)
    intercept = float(g_nz.mean() - slope * r_nz.mean())

    logger.info(f"Costes regression: slope={slope:.4f}, intercept={intercept:.4f}, r={pearson_r:.4f}")

    best_thr_r = r_max
    best_thr_g = g_max
    min_abs_corr = 1.0

    r_step = (r_max - r_min) / max_iterations

    for i in range(max_iterations):
        thr_r = r_max - i * r_step
        thr_g = slope * thr_r + intercept
        thr_g = max(g_min, min(g_max, thr_g))

        below_mask = (red_flat < thr_r) & (green_flat < thr_g)
        if int(below_mask.sum()) < 100:
            continue

        r_below = red_flat[below_mask]
        g_below = green_flat[below_mask]
        if float(r_below.std()) == 0.0 or float(g_below.std()) == 0.0:
            continue

        below_corr = float(np.corrcoef(r_below, g_below)[0, 1])
        if np.isnan(below_corr):
            continue

        abs_corr = abs(below_corr)
        if abs_corr < min_abs_corr:
            min_abs_corr = abs_corr
            best_thr_r = float(thr_r)
            best_thr_g = float(thr_g)

        if abs_corr < 0.01:
            break

    logger.info(f"Costes thresholds: red={best_thr_r:.4f}, green={best_thr_g:.4f}, |r|={min_abs_corr:.4f}")
    return float(best_thr_r), float(best_thr_g)


def compute_colocalization_metrics(
    red: np.ndarray,
    green: np.ndarray,
    thr_red: float,
    thr_green: float,
    pearson_mode: str = "union_fg",
    roi_mask: Optional[np.ndarray] = None,
) -> Dict[str, Any]:
    """Compute colocalization metrics."""
    pearson_mode = (pearson_mode or "union_fg").lower()

    mask_red = red >= thr_red
    mask_green = green >= thr_green
    mask_coloc = mask_red & mask_green

    if roi_mask is not None:
        roi_mask = roi_mask.astype(bool, copy=False)
        mask_red = mask_red & roi_mask
        mask_green = mask_green & roi_mask
        mask_coloc = mask_coloc & roi_mask

    mask_red_neg = ~mask_red
    mask_green_neg = ~mask_green

    n_red_fg = int(mask_red.sum())
    n_green_fg = int(mask_green.sum())
    n_coloc = int(mask_coloc.sum())

    frac_red = n_coloc / n_red_fg if n_red_fg > 0 else 0.0
    frac_green = n_coloc / n_green_fg if n_green_fg > 0 else 0.0

    enrichment_green_at_R = 0.0
    enrichment_red_at_G = 0.0

    if int(mask_red.sum()) > 0 and int(mask_red_neg.sum()) > 0:
        mean_green_at_R_pos = float(green[mask_red].mean())
        mean_green_at_R_neg = float(green[mask_red_neg].mean())
        if np.isfinite(mean_green_at_R_pos) and np.isfinite(mean_green_at_R_neg) and mean_green_at_R_neg > 0:
            enrichment_green_at_R = float(mean_green_at_R_pos / mean_green_at_R_neg)

    if int(mask_green.sum()) > 0 and int(mask_green_neg.sum()) > 0:
        mean_red_at_G_pos = float(red[mask_green].mean())
        mean_red_at_G_neg = float(red[mask_green_neg].mean())
        if np.isfinite(mean_red_at_G_pos) and np.isfinite(mean_red_at_G_neg) and mean_red_at_G_neg > 0:
            enrichment_red_at_G = float(mean_red_at_G_pos / mean_red_at_G_neg)

    if pearson_mode == "roi_all":
        pearson_mask = roi_mask if roi_mask is not None else np.ones_like(mask_red, dtype=bool)
    elif pearson_mode == "both_fg":
        pearson_mask = mask_red & mask_green
    else:
        pearson_mask = mask_red | mask_green

    pearson_n = int(pearson_mask.sum())

    if pearson_n > 1:
        r_vals = red[pearson_mask]
        g_vals = green[pearson_mask]
        if float(r_vals.std()) > 0.0 and float(g_vals.std()) > 0.0:
            pearson_r = float(np.corrcoef(r_vals, g_vals)[0, 1])
        else:
            pearson_r = 0.0
    else:
        pearson_r = 0.0

    if n_coloc > 0:
        r_coloc_sum = float(red[mask_coloc].sum())
        g_coloc_sum = float(green[mask_coloc].sum())
        r_total = float(red[mask_red].sum()) if n_red_fg > 0 else 0.0
        g_total = float(green[mask_green].sum()) if n_green_fg > 0 else 0.0
        m1 = float(r_coloc_sum / r_total) if r_total > 0 else 0.0
        m2 = float(g_coloc_sum / g_total) if g_total > 0 else 0.0
    else:
        m1, m2 = 0.0, 0.0

    return {
        "pearson_r": pearson_r,
        "pearson_mode": pearson_mode,
        "pearson_n": pearson_n,
        "manders_m1": m1,
        "manders_m2": m2,
        "fraction_coloc_red": float(frac_red),
        "fraction_coloc_green": float(frac_green),
        "enrichment_green_at_R": float(enrichment_green_at_R),
        "enrichment_red_at_G": float(enrichment_red_at_G),
        "n_red_fg": n_red_fg,
        "n_green_fg": n_green_fg,
        "n_coloc": n_coloc,
        "threshold_red": float(thr_red),
        "threshold_green": float(thr_green),
    }


def costes_significance_test(
    red: np.ndarray,
    green: np.ndarray,
    thr_red: float,
    thr_green: float,
    n_iterations: int = 200,
    block_size: int = 8,
) -> Dict[str, Any]:
    """
    Perform Costes' randomization-based significance test.
    
    This test scrambles one image by randomly shuffling blocks and compares
    the original Pearson r to the distribution of randomized r values.
    
    Args:
        red: Red channel image (2D or 3D)
        green: Green channel image (2D or 3D)
        thr_red: Threshold for red channel
        thr_green: Threshold for green channel
        n_iterations: Number of randomization iterations (default 200)
        block_size: Size of blocks for scrambling (default 8 pixels)
    
    Returns:
        Dictionary with significance test results
    """
    # Use MIP for 3D stacks
    if red.ndim == 3:
        red_2d = red.max(axis=0)
        green_2d = green.max(axis=0)
    else:
        red_2d = red
        green_2d = green
    
    # Create foreground mask (union of both channels above threshold)
    mask_fg = (red_2d >= thr_red) | (green_2d >= thr_green)
    
    # Calculate original Pearson r in foreground
    red_fg = red_2d[mask_fg].ravel()
    green_fg = green_2d[mask_fg].ravel()
    
    if red_fg.size < 100 or float(red_fg.std()) == 0 or float(green_fg.std()) == 0:
        return {
            "original_r": 0.0,
            "p_value": 1.0,
            "mean_random_r": 0.0,
            "std_random_r": 0.0,
            "n_iterations": n_iterations,
            "is_significant": False,
            "significance_level": 0.05,
        }
    
    original_r = float(np.corrcoef(red_fg, green_fg)[0, 1])
    if np.isnan(original_r):
        original_r = 0.0
    
    # Scramble green channel by shuffling blocks
    h, w = green_2d.shape
    random_rs = []
    
    for _ in range(n_iterations):
        # Create scrambled version of green channel
        scrambled = np.zeros_like(green_2d)
        
        # Divide into blocks and shuffle
        n_blocks_h = max(1, h // block_size)
        n_blocks_w = max(1, w // block_size)
        
        blocks = []
        for i in range(n_blocks_h):
            for j in range(n_blocks_w):
                y_start = i * block_size
                y_end = min((i + 1) * block_size, h)
                x_start = j * block_size
                x_end = min((j + 1) * block_size, w)
                blocks.append(green_2d[y_start:y_end, x_start:x_end].copy())
        
        # Shuffle blocks
        np.random.shuffle(blocks)
        
        # Reassemble scrambled image
        idx = 0
        for i in range(n_blocks_h):
            for j in range(n_blocks_w):
                y_start = i * block_size
                y_end = min((i + 1) * block_size, h)
                x_start = j * block_size
                x_end = min((j + 1) * block_size, w)
                block = blocks[idx]
                # Handle edge blocks with different sizes
                scrambled[y_start:y_end, x_start:x_end] = block[:y_end-y_start, :x_end-x_start]
                idx += 1
        
        # Calculate Pearson r with scrambled image
        scrambled_fg = scrambled[mask_fg].ravel()
        if scrambled_fg.size > 1 and float(scrambled_fg.std()) > 0:
            rand_r = float(np.corrcoef(red_fg, scrambled_fg)[0, 1])
            if not np.isnan(rand_r):
                random_rs.append(rand_r)
    
    if len(random_rs) == 0:
        return {
            "original_r": original_r,
            "p_value": 1.0,
            "mean_random_r": 0.0,
            "std_random_r": 0.0,
            "n_iterations": n_iterations,
            "is_significant": False,
            "significance_level": 0.05,
        }
    
    random_rs = np.array(random_rs)
    mean_random_r = float(random_rs.mean())
    std_random_r = float(random_rs.std())
    
    # Calculate p-value (proportion of random r >= original r)
    # For positive correlation, we check how many random values are >= original
    if original_r >= 0:
        p_value = float(np.sum(random_rs >= original_r) / len(random_rs))
    else:
        p_value = float(np.sum(random_rs <= original_r) / len(random_rs))
    
    # Ensure p-value has a minimum (can't be exactly 0 with finite iterations)
    if p_value == 0:
        p_value = 1.0 / (n_iterations + 1)
    
    is_significant = p_value < 0.05
    
    logger.info(f"Costes significance: r={original_r:.4f}, p={p_value:.4f}, significant={is_significant}")
    
    return {
        "original_r": round(original_r, 4),
        "p_value": round(p_value, 4),
        "mean_random_r": round(mean_random_r, 4),
        "std_random_r": round(std_random_r, 4),
        "n_iterations": n_iterations,
        "is_significant": is_significant,
        "significance_level": 0.05,
    }


def van_steensel_ccf_2d(
    red_2d: np.ndarray,
    green_2d: np.ndarray,
    max_shift: int = 25,
    axis: int = 1,
    mask: Optional[np.ndarray] = None,
) -> Tuple[List[int], List[float], int, float]:
    """Compute Van Steensel CCF for 2D image."""
    shifts = list(range(-max_shift, max_shift + 1))
    correlations: List[float] = []

    if mask is not None:
        mask = mask.astype(bool, copy=False)

    for s in shifts:
        if axis == 1:
            if s > 0:
                r_part = red_2d[:, s:]
                g_part = green_2d[:, :-s]
                m_part = (mask[:, s:] & mask[:, :-s]) if mask is not None else None
            elif s < 0:
                r_part = red_2d[:, :s]
                g_part = green_2d[:, -s:]
                m_part = (mask[:, :s] & mask[:, -s:]) if mask is not None else None
            else:
                r_part = red_2d
                g_part = green_2d
                m_part = mask
        else:
            if s > 0:
                r_part = red_2d[s:, :]
                g_part = green_2d[:-s, :]
                m_part = (mask[s:, :] & mask[:-s, :]) if mask is not None else None
            elif s < 0:
                r_part = red_2d[:s, :]
                g_part = green_2d[-s:, :]
                m_part = (mask[:s, :] & mask[-s:, :]) if mask is not None else None
            else:
                r_part = red_2d
                g_part = green_2d
                m_part = mask

        if m_part is not None:
            r_flat = r_part[m_part].ravel()
            g_flat = g_part[m_part].ravel()
        else:
            r_flat = r_part.ravel()
            g_flat = g_part.ravel()

        if r_flat.size > 1 and float(r_flat.std()) > 0.0 and float(g_flat.std()) > 0.0:
            corr = float(np.corrcoef(r_flat, g_flat)[0, 1])
            correlations.append(corr if not np.isnan(corr) else 0.0)
        else:
            correlations.append(0.0)

    best_idx = int(np.argmax(correlations))
    return shifts, correlations, shifts[best_idx], correlations[best_idx]


def create_mip(stack: np.ndarray) -> np.ndarray:
    """Create Maximum Intensity Projection."""
    if stack.ndim == 3:
        return stack.max(axis=0)
    return stack


def get_histogram_data(data: np.ndarray, bins: int = 100) -> Dict[str, Any]:
    """Compute histogram data."""
    hist, bin_edges = np.histogram(data.ravel(), bins=bins)
    bin_centers = (bin_edges[:-1] + bin_edges[1:]) / 2.0
    return {"values": hist.tolist(), "bins": bin_centers.tolist()}


def get_scatter_data(red: np.ndarray, green: np.ndarray, max_points: int = 5000, rng_seed: int = DEFAULT_RNG_SEED) -> Dict[str, Any]:
    """Get scatter plot data."""
    r_flat = red.ravel()
    g_flat = green.ravel()

    if r_flat.size > max_points:
        rng = np.random.default_rng(rng_seed)
        idx = rng.choice(r_flat.size, max_points, replace=False)
        r_flat = r_flat[idx]
        g_flat = g_flat[idx]

    return {"red": r_flat.tolist(), "green": g_flat.tolist()}


def stack_to_volume_data(stack: np.ndarray, max_xy_size: int = 256, max_voxels: int = 1500000) -> Dict[str, Any]:
    """Convert stack to volume data for 3D visualization."""
    z, y, x = stack.shape
    original_shape = [int(z), int(y), int(x)]

    xy_factor = max(1, int(np.ceil(max(y, x) / max_xy_size)))

    def _ds(arr: np.ndarray, factor: int) -> np.ndarray:
        if factor <= 1:
            return arr
        return arr[:, ::factor, ::factor]

    ds = _ds(stack, xy_factor)

    z2, y2, x2 = ds.shape
    voxels = int(z2 * y2 * x2)
    if voxels > max_voxels:
        scale = float(np.sqrt(voxels / max_voxels))
        extra = int(np.ceil(scale))
        xy_factor = max(1, xy_factor * extra)
        ds = _ds(stack, xy_factor)

    z3, y3, x3 = ds.shape
    normalized = normalize_stack(ds)
    scaled = (normalized * 255.0).astype(np.uint8)

    return {
        "data": scaled.flatten().tolist(),
        "dimensions": [int(x3), int(y3), int(z3)],
        "original_shape": original_shape,
        "downsample_xy_factor": int(xy_factor),
    }


# ======================
# API Endpoints
# ======================
@api_router.get("/")
async def root():
    return {"message": "Lumina Colocalization Analysis API", "persistence": bool(db is not None)}


@api_router.post("/upload/analyze")
async def analyze_images(
    red_channel: UploadFile = File(...),
    green_channel: UploadFile = File(...),
    threshold_method: str = Form("otsu"),
    percentile: float = Form(75.0),
    pearson_mode: str = Form("union_fg"),
    include_volumes: bool = Form(True),
    max_xy_size: int = Form(256),
    max_voxels: int = Form(1500000),
    # ROI parameters (0-100 percentages)
    roi_enabled: bool = Form(False),
    roi_x_min: float = Form(0),
    roi_x_max: float = Form(100),
    roi_y_min: float = Form(0),
    roi_y_max: float = Form(100),
    roi_z_min: float = Form(0),
    roi_z_max: float = Form(100),
):
    """Upload and analyze red/green channel TIFF stacks (3D stack mode)."""
    try:
        red_bytes = await red_channel.read()
        green_bytes = await green_channel.read()

        red_stack = load_tiff_stack(red_bytes, channel_hint="red")
        green_stack = load_tiff_stack(green_bytes, channel_hint="green")

        logger.info(f"Loaded red stack: {red_stack.shape}, green stack: {green_stack.shape}")
        logger.info(f"Using threshold method: {threshold_method}, pearson_mode: {pearson_mode}")

        if red_stack.shape != green_stack.shape:
            min_z = min(red_stack.shape[0], green_stack.shape[0])
            min_y = min(red_stack.shape[1], green_stack.shape[1])
            min_x = min(red_stack.shape[2], green_stack.shape[2])
            red_stack = red_stack[:min_z, :min_y, :min_x]
            green_stack = green_stack[:min_z, :min_y, :min_x]
            logger.info(f"Matched shapes to: {red_stack.shape}")

        # Store original shape for reference
        original_shape = list(red_stack.shape)
        
        # Apply 3D ROI cropping if enabled
        roi_info = None
        if roi_enabled:
            z_dim, y_dim, x_dim = red_stack.shape
            
            # Convert percentages to pixel indices
            x_start = int(x_dim * roi_x_min / 100)
            x_end = int(x_dim * roi_x_max / 100)
            y_start = int(y_dim * roi_y_min / 100)
            y_end = int(y_dim * roi_y_max / 100)
            z_start = int(z_dim * roi_z_min / 100)
            z_end = int(z_dim * roi_z_max / 100)
            
            # Ensure valid ranges
            x_start, x_end = max(0, x_start), min(x_dim, max(x_start + 1, x_end))
            y_start, y_end = max(0, y_start), min(y_dim, max(y_start + 1, y_end))
            z_start, z_end = max(0, z_start), min(z_dim, max(z_start + 1, z_end))
            
            # Crop the stacks
            red_stack = red_stack[z_start:z_end, y_start:y_end, x_start:x_end]
            green_stack = green_stack[z_start:z_end, y_start:y_end, x_start:x_end]
            
            roi_info = {
                "enabled": True,
                "original_shape": original_shape,
                "roi_bounds": {
                    "x": [int(x_start), int(x_end)],
                    "y": [int(y_start), int(y_end)],
                    "z": [int(z_start), int(z_end)]
                },
                "roi_percentages": {
                    "x": [float(roi_x_min), float(roi_x_max)],
                    "y": [float(roi_y_min), float(roi_y_max)],
                    "z": [float(roi_z_min), float(roi_z_max)]
                }
            }
            logger.info(f"ROI applied: {red_stack.shape} from original {original_shape}")
        
        red_norm = normalize_stack(red_stack)
        green_norm = normalize_stack(green_stack)

        threshold_method_l = (threshold_method or "otsu").lower()
        if threshold_method_l == "costes":
            thr_red, thr_green = compute_costes_threshold(red_norm, green_norm)
        else:
            thr_red = compute_threshold(red_norm, threshold_method_l, percentile)
            thr_green = compute_threshold(green_norm, threshold_method_l, percentile)

        metrics = compute_colocalization_metrics(red_norm, green_norm, thr_red, thr_green, pearson_mode=pearson_mode)
        metrics["threshold_method"] = threshold_method_l

        # Perform Costes' significance test
        costes_result = costes_significance_test(red_norm, green_norm, thr_red, thr_green)
        metrics["costes_p_value"] = costes_result["p_value"]
        metrics["costes_significant"] = costes_result["is_significant"]

        red_mip = create_mip(red_norm)
        green_mip = create_mip(green_norm)

        mask_red = red_norm >= thr_red
        mask_green = green_norm >= thr_green

        red_hist = get_histogram_data(red_norm[mask_red]) if int(mask_red.sum()) > 0 else {"values": [], "bins": []}
        green_hist = get_histogram_data(green_norm[mask_green]) if int(mask_green.sum()) > 0 else {"values": [], "bins": []}

        scatter = get_scatter_data(red_norm, green_norm)

        shifts, correlations, best_shift, best_corr = van_steensel_ccf_2d(red_mip, green_mip)

        volumes = None
        if include_volumes:
            volumes = {
                "red": stack_to_volume_data(red_norm, max_xy_size=max_xy_size, max_voxels=max_voxels),
                "green": stack_to_volume_data(green_norm, max_xy_size=max_xy_size, max_voxels=max_voxels),
            }

        stored_id = None
        if db is not None:
            try:
                result = AnalysisResult(
                    **metrics,
                    id=str(uuid.uuid4()),
                    timestamp=datetime.now(timezone.utc).isoformat(),
                )
                doc = result.model_dump()
                await db.analyses.insert_one(doc)
                stored_id = doc.get("id")
            except Exception as e:
                logger.warning(f"MongoDB insert failed; continuing without persistence. Reason: {e}")
                stored_id = None

        return {
            "success": True,
            "metrics": metrics,
            "histograms": {"red": red_hist, "green": green_hist},
            "scatter": scatter,
            "volumes": volumes,
            "ccf": {
                "shifts": shifts,
                "correlations": correlations,
                "best_shift": best_shift,
                "best_correlation": best_corr,
            },
            "stack_info": {
                "mode": "3d_stack",
                "shape": list(red_stack.shape),
                "original_shape": original_shape,
                "n_slices": int(red_stack.shape[0]),
            },
            "roi": roi_info,
            "persistence": {"enabled": bool(db is not None), "stored_id": stored_id},
        }

    except Exception as e:
        logger.error(f"Analysis error: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@api_router.post("/upload/timelapse")
async def analyze_timelapse(
    red_channel: UploadFile = File(...),
    green_channel: UploadFile = File(...),
    threshold_method: str = Form("otsu"),
    threshold_strategy: str = Form("per_frame"),
    pearson_mode: str = Form("union_fg"),
    include_frames_data: str = Form("true"),
    max_frame_dim: int = Form(512),
    # ROI parameters (0-100 percentages) - only X and Y for time-lapse
    roi_enabled: str = Form("false"),
    roi_x_min: float = Form(0),
    roi_x_max: float = Form(100),
    roi_y_min: float = Form(0),
    roi_y_max: float = Form(100),
):
    """Analyze time-lapse (T, Y, X) data with per-frame or global thresholding."""
    try:
        # Parse boolean strings
        roi_enabled_bool = roi_enabled.lower() in ("true", "1", "yes")
        include_frames_data_bool = include_frames_data.lower() in ("true", "1", "yes")
        
        logger.info(f"Time-lapse ROI enabled: {roi_enabled_bool}, X: {roi_x_min}-{roi_x_max}, Y: {roi_y_min}-{roi_y_max}")
        
        red_bytes = await red_channel.read()
        green_bytes = await green_channel.read()

        red_stack = load_tiff_stack(red_bytes, channel_hint="red")
        green_stack = load_tiff_stack(green_bytes, channel_hint="green")

        logger.info(f"Time-lapse: red {red_stack.shape}, green {green_stack.shape}")

        threshold_method_l = (threshold_method or "otsu").lower()
        threshold_strategy_l = (threshold_strategy or "per_frame").lower()

        if red_stack.shape != green_stack.shape:
            min_t = min(red_stack.shape[0], green_stack.shape[0])
            min_y = min(red_stack.shape[1], green_stack.shape[1])
            min_x = min(red_stack.shape[2], green_stack.shape[2])
            red_stack = red_stack[:min_t, :min_y, :min_x]
            green_stack = green_stack[:min_t, :min_y, :min_x]
            logger.info(f"Matched shapes to: {red_stack.shape}")

        # Store original shape for reference
        original_shape = list(red_stack.shape)
        
        # Apply 2D ROI cropping (X, Y only) if enabled - applies to all frames
        roi_info = None
        if roi_enabled_bool:
            t_dim, y_dim, x_dim = red_stack.shape
            
            # Convert percentages to pixel indices
            x_start = int(x_dim * roi_x_min / 100)
            x_end = int(x_dim * roi_x_max / 100)
            y_start = int(y_dim * roi_y_min / 100)
            y_end = int(y_dim * roi_y_max / 100)
            
            # Ensure valid ranges
            x_start, x_end = max(0, x_start), min(x_dim, max(x_start + 1, x_end))
            y_start, y_end = max(0, y_start), min(y_dim, max(y_start + 1, y_end))
            
            # Crop the stacks (all frames)
            red_stack = red_stack[:, y_start:y_end, x_start:x_end]
            green_stack = green_stack[:, y_start:y_end, x_start:x_end]
            
            roi_info = {
                "enabled": True,
                "original_shape": original_shape,
                "roi_bounds": {
                    "x": [int(x_start), int(x_end)],
                    "y": [int(y_start), int(y_end)]
                },
                "roi_percentages": {
                    "x": [float(roi_x_min), float(roi_x_max)],
                    "y": [float(roi_y_min), float(roi_y_max)]
                }
            }
            logger.info(f"Time-lapse ROI applied: {red_stack.shape} from original {original_shape}")

        n_frames = int(red_stack.shape[0])

        red_norm = normalize_stack(red_stack)
        green_norm = normalize_stack(green_stack)

        if threshold_strategy_l == "global":
            if threshold_method_l == "costes":
                global_thr_red, global_thr_green = compute_costes_threshold(red_norm, green_norm)
            else:
                global_thr_red = compute_threshold(red_norm, threshold_method_l)
                global_thr_green = compute_threshold(green_norm, threshold_method_l)
        else:
            global_thr_red, global_thr_green = None, None

        frame_results: List[Dict[str, Any]] = []
        frames_data: List[Dict[str, Any]] = []

        for t in range(n_frames):
            red_frame = red_norm[t]
            green_frame = green_norm[t]

            if threshold_strategy_l == "per_frame":
                if threshold_method_l == "costes":
                    thr_red, thr_green = compute_costes_threshold(red_frame[np.newaxis, ...], green_frame[np.newaxis, ...])
                else:
                    thr_red = compute_threshold(red_frame, threshold_method_l)
                    thr_green = compute_threshold(green_frame, threshold_method_l)
            else:
                thr_red, thr_green = float(global_thr_red), float(global_thr_green)

            metrics = compute_colocalization_metrics(
                red_frame[np.newaxis, ...],
                green_frame[np.newaxis, ...],
                thr_red,
                thr_green,
                pearson_mode=pearson_mode,
            )
            metrics["frame"] = int(t)
            metrics["threshold_method"] = threshold_method_l
            metrics["threshold_strategy"] = threshold_strategy_l
            frame_results.append(metrics)

            if include_frames_data:
                h, w = red_frame.shape
                factor = max(1, int(np.ceil(max(h, w) / max_frame_dim)))
                red_small = red_frame[::factor, ::factor]
                green_small = green_frame[::factor, ::factor]
                frames_data.append(
                    {
                        "red": (red_small * 255.0).astype(np.uint8).flatten().tolist(),
                        "green": (green_small * 255.0).astype(np.uint8).flatten().tolist(),
                        "width": int(red_small.shape[1]),
                        "height": int(red_small.shape[0]),
                        "downsample_factor": int(factor),
                    }
                )

        return {
            "success": True,
            "mode": "timelapse_2d",
            "n_frames": n_frames,
            "frame_results": frame_results,
            "frames_data": frames_data if include_frames_data_bool else None,
            "threshold_strategy": threshold_strategy_l,
            "stack_info": {
                "shape": list(red_stack.shape),
                "original_shape": original_shape,
            },
            "roi": roi_info,
        }

    except Exception as e:
        logger.error(f"Timelapse analysis error: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@api_router.get("/analyses", response_model=List[AnalysisResult])
async def get_analyses():
    """Get all saved analyses (returns [] if persistence disabled)."""
    if db is None:
        return []
    analyses = await db.analyses.find({}, {"_id": 0}).to_list(100)
    return analyses


@api_router.delete("/analyses/{analysis_id}")
async def delete_analysis(analysis_id: str):
    """Delete an analysis."""
    if db is None:
        raise HTTPException(status_code=501, detail="Persistence disabled (MongoDB not configured).")
    result = await db.analyses.delete_one({"id": analysis_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Analysis not found")
    return {"success": True}


@api_router.get("/analyses/export")
async def export_analyses():
    """Export analyses as CSV-compatible JSON."""
    if db is None:
        return {"data": []}
    analyses = await db.analyses.find({}, {"_id": 0}).to_list(1000)
    return {"data": analyses}

@api_router.post("/visit")
async def log_visit(request: Request):
    """Log a page visit and return total count"""
    try:
        # DB might be None if MongoDB isn't configured, handled gracefully
        visitor_data = {
            "ip": request.client.host,
            "user_agent": request.headers.get("user-agent", "unknown"),
            "timestamp": datetime.now(timezone.utc),
            "path": request.query_params.get("path", "/")
        }
        total_visits = 0
        if db is not None:
            await db.visitors.insert_one(visitor_data)
            total_visits = await db.visitors.count_documents({})
        return {"success": True, "total_visits": total_visits}
    except Exception as e:
        logger.error(f"Log visit error: {e}")
        return {"success": False, "total_visits": 0}

@api_router.get("/stats")
async def get_stats(limit: int = 100):
    """Get visit statistics and logs"""
    try:
        total_visits = 0
        recent_visitors = []
        if db is not None:
            total_visits = await db.visitors.count_documents({})
            recent_visitors = await db.visitors.find({}, {"_id": 0}).sort("timestamp", -1).limit(limit).to_list(length=limit)
        return {
            "total_visits": total_visits,
            "recent_visitors": recent_visitors
        }
    except Exception as e:
        logger.error(f"Get stats error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ======================
# Security & CORS
# ======================

@app.middleware("http")
async def add_security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    # Hide the server information
    if "Server" in response.headers:
        del response.headers["Server"]
    return response

# Include router
app.include_router(api_router)

# CORS configuration
origins = os.environ.get("CORS_ORIGINS", "*").split(",")
allow_all = "*" in origins or os.environ.get('CORS_ALLOW_ALL', 'true').lower() == 'true'

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if allow_all else origins,
    allow_credentials=not allow_all, # credentials cannot be used with "*"
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("shutdown")
async def shutdown_db_client():
    if client is not None:
        client.close()
