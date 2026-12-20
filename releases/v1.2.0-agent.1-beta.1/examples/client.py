import asyncio
import json
import sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    root = Path("demo").resolve()
    raw = json.loads((root / "request.json").read_text(encoding="utf-8"))
    raw["configs"]["output_filename"] = str(root / "mcp-trail.png")
    server = StdioServerParameters(
        command=sys.executable,
        args=[str(Path("launcher.py").resolve()), "mcp", "--allow-root", str(root)]
    )
    async with stdio_client(server) as streams, ClientSession(*streams) as session:
        await session.initialize()
        print([t.name for t in (await session.list_tools()).tools])

        async def call(name, args):
            reply = await session.call_tool(name, args)
            obj = reply.structured_content
            if reply.is_error or not obj or not obj.get("ok"):
                raise RuntimeError(obj or reply.content)
            if obj["warnings"]:
                print(obj["warnings"])
            return obj["data"]

        await call("get_workflow_schema", {
            "workflow": raw["workflow"], "routes": raw["routes"], "include_advanced": True
        })
        print(await call("check_inputs", {
            "inputs": raw["inputs"], "workflow": raw["workflow"], "deep": True
        }))
        plan = await call("plan_run", {"request": raw})
        print(plan["outputs"], plan["problems"])
        if not plan["runnable"] or "--run" not in sys.argv:
            return
        job = await call("start_run", {"request": raw, "timeout_s": 120})
        jid = job["job_id"]
        print(jid)
        cursor = 0
        while True:
            status = await call("get_run", {"job_id": jid, "wait_s": 5})
            while True:
                page = await call("get_run_events", {"job_id": jid, "cursor": cursor})
                print(page["events"])
                cursor = page["next_cursor"]
                if not page["has_more"]:
                    break
            if status["state"] != "running":
                break
        result = status.get("result") or {}
        if status["state"] != "succeeded" or not result.get("ok"):
            raise RuntimeError(status)
        print(result["data"]["outputs"], result["warnings"])
        print(await call("preview_image", {"path": raw["configs"]["output_filename"]}))

if __name__ == "__main__":
    asyncio.run(main())
