"""مساعد مشترك لاختبارات سير عمل الإلغاء (رفع <- اعتماد <- صرف) في Stage 7-C3."""
from typing import Any, Dict, Optional


async def perform_cancellation_workflow(
    requester_client: Any,
    requester_headers: Dict[str, str],
    approver_client: Any,
    approver_headers: Dict[str, str],
    booking_id: int,
    *,
    reason: str,
    proposed_refund: float = 0.0,
    approved_refund: Optional[float] = None,
    note: Optional[str] = None,
    disburse: bool = True,
    disburser_client: Optional[Any] = None,
    disburser_headers: Optional[Dict[str, str]] = None,
    payment_method: str = "cash",
    reference_number: Optional[str] = None,
) -> Dict[str, Any]:
    create_res = await requester_client.post(
        f"/api/bookings/{booking_id}/cancellation-requests",
        json={"reason": reason, "proposed_refund": proposed_refund},
        headers=requester_headers,
    )
    assert create_res.status_code == 201, create_res.text
    req_data = create_res.json()
    req_id = req_data["id"]

    approve_payload: Dict[str, Any] = {}
    if approved_refund is not None:
        approve_payload["approved_refund"] = approved_refund
    if note is not None:
        approve_payload["note"] = note

    approve_res = await approver_client.post(
        f"/api/cancellation-requests/{req_id}/approve",
        json=approve_payload,
        headers=approver_headers,
    )
    assert approve_res.status_code == 200, approve_res.text
    app_data = approve_res.json()

    disb_res = None
    if disburse and app_data["status"] == "approved_pending_disbursement":
        d_client = disburser_client or approver_client
        d_headers = disburser_headers or approver_headers
        disb_res = await d_client.post(
            f"/api/cancellation-requests/{req_id}/disburse",
            json={"payment_method": payment_method, "reference_number": reference_number},
            headers=d_headers,
        )
        assert disb_res.status_code == 200, disb_res.text

    return {
        "request": req_data,
        "approve": app_data,
        "disburse": disb_res.json() if disb_res is not None else None,
    }
