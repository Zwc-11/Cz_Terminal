from __future__ import annotations

from fastapi import APIRouter, Query

from bmxbt.config import Settings, load_settings
from bmxbt.exchanges.deepcoin import DeepcoinAPIError, DeepcoinClient

from ..contracts import ApiResponse, DeepcoinAccountOverview


router = APIRouter(tags=["deepcoin"])


def _empty_overview(
    settings: Settings,
    *,
    status: str,
    configured: bool,
    connected: bool,
    inst_id: str | None,
    error: str | None,
) -> DeepcoinAccountOverview:
    return DeepcoinAccountOverview(
        as_of_utc="",
        provider="deepcoin",
        uid=settings.deepcoin_uid,
        account_label=settings.deepcoin_account_label,
        inst_type=settings.deepcoin_inst_type,
        rest_base=settings.deepcoin_rest_base,
        private_ws_url=settings.deepcoin_private_ws_url,
        configured=configured,
        connected=connected,
        status=status,
        selected_instrument_id=inst_id or settings.deepcoin_default_inst_id,
        primary_currency=settings.deepcoin_default_ccy,
        primary_equity=0.0,
        primary_available=0.0,
        primary_frozen=0.0,
        primary_unrealized_pnl=0.0,
        balances=[],
        positions=[],
        recent_orders=[],
        recent_fills=[],
        error=error,
    )


@router.get(
    "/exchange/deepcoin/account/overview",
    response_model=ApiResponse[DeepcoinAccountOverview],
)
def deepcoin_account_overview(
    inst_id: str | None = Query(default=None),
    orders_limit: int = Query(default=20, ge=1, le=100),
    fills_limit: int = Query(default=20, ge=1, le=100),
) -> ApiResponse[DeepcoinAccountOverview]:
    settings = load_settings()
    client = DeepcoinClient(settings)

    if not client.is_configured():
        return ApiResponse(
            data=_empty_overview(
                settings,
                status="not_configured",
                configured=False,
                connected=False,
                inst_id=inst_id,
                error=(
                    "Set DEEPCOIN_API_KEY, DEEPCOIN_SECRET_KEY, and "
                    "DEEPCOIN_PASSPHRASE on the backend to connect your account."
                ),
            ),
            warnings=["deepcoin_not_configured"],
        )

    try:
        overview = DeepcoinAccountOverview(
            **client.fetch_account_overview(
                inst_id=inst_id,
                orders_limit=orders_limit,
                fills_limit=fills_limit,
            )
        )
    except DeepcoinAPIError as exc:
        return ApiResponse(
            data=_empty_overview(
                settings,
                status="error",
                configured=True,
                connected=False,
                inst_id=inst_id,
                error=str(exc),
            ),
            warnings=[f"deepcoin_account_unavailable: {exc}"],
        )

    return ApiResponse(data=overview)
