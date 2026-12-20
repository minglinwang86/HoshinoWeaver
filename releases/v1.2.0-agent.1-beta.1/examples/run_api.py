import asyncio
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path.cwd()))  # 从可信的源码根目录运行
from hoshicore.engine import service as api

async def main():
    root = Path("demo").resolve()
    policy = api.PathPolicy.from_environment([str(root)])
    raw = json.loads((root / "request.json").read_text(encoding="utf-8"))
    request = api.build_request(raw, policy, allow_programs=False)
    plan, problems = api.plan_run(request)
    if not plan["runnable"]:
        print(plan["problems"])
        return
    print(plan["outputs"], plan["warnings"])
    result, warnings = await api.execute(
        request, api.RunOptions(timeout_s=120), emit=print
    )
    print(result["outputs"], warnings)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except api.ServiceError as exc:
        print(exc.to_dict())
        raise
