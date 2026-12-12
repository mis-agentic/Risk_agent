"""重新建立內容雜湊彼此一致的臺灣 v2 四種介面樣本，保留固定模擬時鐘。"""
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from risk_agent.tw_demo import run_demo

if __name__ == "__main__":
    print(run_demo(write_examples=True))
