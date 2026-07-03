from __future__ import annotations

from pathlib import Path
from typing import Any, Dict
import os

from dotenv import load_dotenv
from pydantic import BaseModel, Field
import yaml

from bmxbt.repro import apply_seed

class Settings(BaseModel):
    data_root: Path = Path("data")
    raw_root: Path = Path("data/Binance_data")
    lake_root: Path = Path("data/lake")
    cache_root: Path = Path("data/cache")
    journal_db_path: Path = Path("data/state/trading_memory.db")
    deepcoin_rest_base: str = "https://api.deepcoin.com"
    deepcoin_private_ws_url: str = "wss://stream.deepcoin.com/v1/private"
    deepcoin_api_key: str | None = None
    deepcoin_secret_key: str | None = None
    deepcoin_passphrase: str | None = None
    deepcoin_uid: str | None = None
    deepcoin_account_label: str = "primary"
    deepcoin_inst_type: str = "SWAP"
    deepcoin_default_ccy: str = "USDT"
    deepcoin_default_inst_id: str | None = None
    deepcoin_timeout_s: float = Field(default=8.0, gt=0)
    depth_levels: int = Field(default=20, ge=1)
    timestamp_unit: str = Field(default="auto")
    seed: int = Field(default=42, ge=0)


def _find_repo_root() -> Path | None:
    for base in (Path.cwd(), Path(__file__).resolve()):
        for parent in (base, *base.parents):
            shared_cfg = parent / "shared" / "config"
            if shared_cfg.is_dir():
                return parent
    return None


def _default_roots(data_root: Path) -> Dict[str, Path]:
    return {
        "raw_root": data_root / "Binance_data",
        "lake_root": data_root / "lake",
        "cache_root": data_root / "cache",
        "journal_db_path": data_root / "state" / "trading_memory.db",
    }


def _read_yaml_config(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not data:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"Invalid config in {path}")
    return data


def _env_override() -> Dict[str, Any]:
    mapping = {
        "data_root": ("DATA_ROOT", str),
        "raw_root": ("BMXBT_RAW_ROOT", str),
        "lake_root": ("BMXBT_LAKE_ROOT", str),
        "cache_root": ("BMXBT_CACHE_ROOT", str),
        "journal_db_path": ("BMXBT_JOURNAL_DB_PATH", str),
        "deepcoin_rest_base": ("DEEPCOIN_REST_BASE", str),
        "deepcoin_private_ws_url": ("DEEPCOIN_PRIVATE_WS_URL", str),
        "deepcoin_api_key": ("DEEPCOIN_API_KEY", str),
        "deepcoin_secret_key": ("DEEPCOIN_SECRET_KEY", str),
        "deepcoin_passphrase": ("DEEPCOIN_PASSPHRASE", str),
        "deepcoin_uid": ("DEEPCOIN_UID", str),
        "deepcoin_account_label": ("DEEPCOIN_ACCOUNT_LABEL", str),
        "deepcoin_inst_type": ("DEEPCOIN_INST_TYPE", str),
        "deepcoin_default_ccy": ("DEEPCOIN_DEFAULT_CCY", str),
        "deepcoin_default_inst_id": ("DEEPCOIN_DEFAULT_INST_ID", str),
        "deepcoin_timeout_s": ("DEEPCOIN_TIMEOUT_S", float),
        "depth_levels": ("BMXBT_DEPTH_LEVELS", int),
        "timestamp_unit": ("BMXBT_TIMESTAMP_UNIT", str),
        "seed": ("BMXBT_SEED", int),
    }
    overrides: Dict[str, Any] = {}
    for key, (env_key, cast) in mapping.items():
        val = os.getenv(env_key)
        if val is None:
            continue
        overrides[key] = cast(val)
    return overrides


def _resolve_config_path(config_path: Path | None, repo_root: Path | None) -> Path:
    if config_path:
        return config_path
    env_path = os.getenv("BMXBT_CONFIG")
    if env_path:
        return Path(env_path)
    candidates: list[Path] = []
    if repo_root:
        candidates.append(repo_root / "shared" / "config" / "config.yaml")
        candidates.append(repo_root / "config.yaml")
    candidates.append(Path.cwd() / "shared" / "config" / "config.yaml")
    candidates.append(Path.cwd() / "config.yaml")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def load_settings(config_path: Path | None = None) -> Settings:
    repo_root = _find_repo_root()
    dotenv_path = (repo_root / ".env") if repo_root else None
    load_dotenv(dotenv_path=dotenv_path)
    cfg_path = _resolve_config_path(config_path, repo_root)
    data = _read_yaml_config(cfg_path)
    data.update(_env_override())
    base_root = repo_root or Path.cwd()
    data_root = Path(data.get("data_root", "data"))
    if not data_root.is_absolute():
        data_root = base_root / data_root
    data["data_root"] = data_root
    defaults = _default_roots(data_root)
    for key, value in defaults.items():
        data.setdefault(key, value)
    # Resolve relative paths to absolute paths against repo root
    for path_key in ("raw_root", "lake_root", "cache_root", "journal_db_path"):
        if path_key in data:
            p = Path(data[path_key])
            if not p.is_absolute():
                data[path_key] = base_root / p
    settings = Settings(**data)
    apply_seed(settings.seed)
    return settings
