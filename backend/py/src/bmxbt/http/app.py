from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from bmxbt.terminal_router import router as terminal_router
from bmxbt.wallet_tracker_router import router as wallet_tracker_router

from .routers.backtest_runs import router as backtest_runs_router
from .routers.deepcoin_account import router as deepcoin_account_router
from .routers.market_data import router as market_data_router
from .routers.optimization import router as optimization_router
from .routers.replay import router as replay_router
from .routers.streaming import router as streaming_router
from .routers.strategy import router as strategy_router
from .routers.trading_memory import router as trading_memory_router


def create_app() -> FastAPI:
    app = FastAPI(title="bmxbt API", version="0.2.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(terminal_router)
    app.include_router(wallet_tracker_router)
    app.include_router(deepcoin_account_router)
    app.include_router(market_data_router)
    app.include_router(backtest_runs_router)
    app.include_router(strategy_router)
    app.include_router(optimization_router)
    app.include_router(streaming_router)
    app.include_router(replay_router)
    app.include_router(trading_memory_router)
    return app


app = create_app()
