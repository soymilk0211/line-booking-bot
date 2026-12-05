"""demo 冒煙測試：輸出需與已提交的 docs/demo-output.txt 一致（demo 時間固定、編號已遮蔽）。"""
from pathlib import Path

from linebot_booking import demo


def test_demo_matches_committed_output(capsys):
    demo.main()
    expected = (Path(__file__).resolve().parent.parent / "docs" / "demo-output.txt").read_text(encoding="utf-8")
    assert capsys.readouterr().out == expected
