"""Mock orders and policies. Everything here is made up."""

TODAY = "2026-12-22"

ORDERS = {
    "A-1001": {
        "order_id": "A-1001",
        "item": "卓上ライト",
        "price_yen": 4800,
        "status": "配達済み",
        "delivered_on": "2026-12-15",
        "sale_item": False,
    },
    "A-1002": {
        "order_id": "A-1002",
        "item": "折りたたみ椅子",
        "price_yen": 7200,
        "status": "配達済み",
        "delivered_on": "2026-11-20",
        "sale_item": False,
    },
    "A-1003": {
        "order_id": "A-1003",
        "item": "電気ケトル",
        "price_yen": 5400,
        "status": "配送中",
        "expected_on": "2026-12-24",
        "sale_item": False,
    },
    "A-1004": {
        "order_id": "A-1004",
        "item": "本棚",
        "price_yen": 12800,
        "status": "発送準備中",
        "expected_on": "2026-12-26",
        "sale_item": False,
    },
    "A-1005": {
        "order_id": "A-1005",
        "item": "毛布",
        "price_yen": 2900,
        "status": "配達済み",
        "delivered_on": "2026-12-18",
        "sale_item": True,
    },
    "A-1006": {
        "order_id": "A-1006",
        "item": "掛け時計",
        "price_yen": 3600,
        "status": "配送中",
        "expected_on": "2026-12-18",
        "sale_item": False,
    },
}

POLICIES = {
    "return": [
        {"id": "R1", "text": "商品の到着から14日以内で、未使用の場合に返品できる。"},
        {"id": "R2", "text": "セール品は、初期不良の場合を除き返品できない。"},
        {"id": "R3", "text": "返送料は、お客様の都合ならお客様の負担、初期不良なら当店の負担。"},
        {"id": "R4", "text": "返金は、返品の到着から7営業日以内に行う。"},
    ],
    "shipping": [
        {"id": "S1", "text": "注文の確定から2営業日以内に発送する。"},
        {"id": "S2", "text": "発送後は、お届け先を変更できない。"},
        {"id": "S3", "text": "お届け予定日を3日以上過ぎても届かない場合は、配送状況を調査する。"},
        {"id": "S4", "text": "配達日時は、発送前に限り指定できる。"},
    ],
    "billing": [
        {"id": "B1", "text": "請求額は、商品の価格に送料600円を足した額。"},
        {"id": "B2", "text": "二重に請求した場合は、確認後5営業日以内に返金する。"},
    ],
    "other": [
        {"id": "O1", "text": "領収書は、マイページの注文履歴から発行できる。"},
        {"id": "O2", "text": "ギフト包装は、1点につき300円で承る。"},
        {"id": "O3", "text": "支払い方法は、クレジットカードとコンビニ払い。"},
        {"id": "O4", "text": "ポイントの有効期限は、最後に利用した日から1年。"},
    ],
}
