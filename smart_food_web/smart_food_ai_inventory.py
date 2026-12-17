"""Smart Food AI V1.0 - read-only inventory preparation (step 06)."""
import json
from datetime import date, timedelta


def prepare_inventory(foods, today=None):
    """Return eligible inventory and excluded records; never modify input."""
    today = date.today() if today is None else today
    if not isinstance(foods, list) or len(foods) > 30:
        raise ValueError("庫存必須是最多 30 筆的清單")
    eligible, excluded = [], []
    for item in foods:
        if not isinstance(item, dict):
            excluded.append({"reason": "資料格式不正確"})
            continue
        name, expiry = item.get("name"), item.get("expiry")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40:
            excluded.append({"reason": "食品名稱不正確"})
            continue
        name = name.strip()
        try:
            if not isinstance(expiry, str):
                raise ValueError()
            if len(expiry) == 8 and expiry.isascii() and expiry.isdigit():
                expiry = expiry[:4] + "-" + expiry[4:6] + "-" + expiry[6:]
            if len(expiry) != 10:
                raise ValueError()
            expires = date.fromisoformat(expiry)
            if expires.isoformat() != expiry or not 2000 <= expires.year <= 2099:
                raise ValueError()
        except ValueError:
            excluded.append({"name": name, "reason": "日期格式不正確"})
            continue
        remaining = (expires - today).days
        if remaining <= 0:
            excluded.append({"name": name, "reason": "今日到期" if remaining == 0 else "已過期"})
            continue
        eligible.append({
            "name": name,
            "expiry": expires.isoformat(),
            "days_left": remaining,
            "quantity_status": "未確認",
        })
    eligible.sort(key=lambda item: item["days_left"])
    return {"eligible": eligible, "excluded": excluded}


def self_test():
    today = date.today()
    sample = [
        {"name": "冬粉", "expiry": (today + timedelta(days=10)).strftime("%Y%m%d")},
        {"name": "雞蛋", "expiry": (today + timedelta(days=1)).strftime("%Y%m%d"), "barcode": "", "ack": ""},
        {"name": "牛奶", "expiry": (today - timedelta(days=2)).strftime("%Y%m%d")},
        {"name": "豆漿", "expiry": today.isoformat()},
        {"name": "錯誤日期", "expiry": "20260230"},
    ]
    before = json.dumps(sample, ensure_ascii=False)
    result = prepare_inventory(sample, today)
    assert [f["name"] for f in result["eligible"]] == ["雞蛋", "冬粉"]
    assert [f["reason"] for f in result["excluded"]] == ["已過期", "今日到期", "日期格式不正確"]
    assert all(f["quantity_status"] == "未確認" for f in result["eligible"])
    assert json.dumps(sample, ensure_ascii=False) == before
    assert prepare_inventory([], today) == {"eligible": [], "excluded": []}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("INVENTORY TEST OK")


if __name__ == "__main__":
    self_test()
