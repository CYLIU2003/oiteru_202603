"""Hardware-free handling of a registration-only parent response."""


def handle_registration_response(data, gui_queue, indicate, log):
    if data.get("registration_only") is not True and data.get("scan_only") is not True:
        return False
    # Always consume this touch, even for cancellation, expiry or malformed success.
    # A registration response can never grant motor authorization.
    usage = data.get("scan_purpose") == "usage"
    success = data.get("result_code") in ("REGISTERED", "ALREADY_REGISTERED", "USAGE_FOUND", "CARD_NOT_REGISTERED")
    if usage:
        message = "利用状況を画面で確認してください。カードを離してください" if success else "確認待機を終了しました。画面を確認してください"
    else:
        message = "学生証の登録を確認しました。カードを離してください" if success else "登録待機を終了しました。画面を確認してください"
    gui_queue.put({"nfc": message})
    log("利用確認専用の読み取りを処理しました" if usage else "学生証登録専用の読み取りを処理しました")
    indicate("success" if success else "failure")
    return True
