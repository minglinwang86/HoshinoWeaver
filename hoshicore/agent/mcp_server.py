"""Local stdio tools. Keep workflow semantics and durable jobs in agent.service."""
import base64
from functools import wraps
import json
import math
from typing import Any, Literal

from . import service


def create_server(policy: service.PathPolicy, *, workflow_files=(), allowed_settings=()):
    """Build the optional SDK adapter without importing MCP on normal CLI runs."""
    if not policy.roots:
        raise service.ServiceError("USAGE", "MCP 服务必须用 --allow-root 或 HNW_ALLOWED_ROOTS 指定允许目录")
    from mcp.server.mcpserver import MCPServer
    from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations

    registered = service.register_workflows(workflow_files, policy)
    settings = service.approved_setting_keys(allowed_settings) if allowed_settings else frozenset()

    def workflow_path(name):
        return service.registered_path(registered, name)

    def build(request):
        return service.build_request(request, policy, workflow_file=workflow_path(request.get("workflow")),
                                     allow_programs=False)

    server = MCPServer(
        "HoshinoWeaver", instructions=(
            "Use absolute paths under the allowed roots. Inspect the workflow schema and "
            "plan before running. Never overwrite without user approval. Poll get_run "
            "until terminal and check result.ok before using outputs."))

    def tool(command: str, *, writes: bool = False):
        """SDK runs sync tools on worker threads, including bounded status waits."""
        def register(fn):
            @wraps(fn)
            def call(**kwargs):
                try:
                    return fn(**kwargs)
                except service.ServiceError as error:
                    payload = service.envelope(command, error=error)
                    return CallToolResult(
                        content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
                        structured_content=payload, is_error=True)

            return server.tool(annotations=ToolAnnotations(
                read_only_hint=not writes, destructive_hint=writes, open_world_hint=False))(call)
        return register

    def result(command, data, *, warnings=(), next_tools=(), jpeg=None):
        payload = service.envelope(command, data, warnings=warnings, next=next_tools)
        content = [TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))]
        if jpeg is not None:
            content.append(ImageContent(type="image", mime_type="image/jpeg",
                                        data=base64.b64encode(jpeg).decode("ascii")))
        return CallToolResult(content=content, structured_content=payload)

    @tool("allsky", writes=True)
    def render_allsky(request: dict[str, Any]) -> CallToolResult:
        """Reproject a leveled 2:1 equirectangular source into a new PNG/TIFF output.
        Request: source, output, preset (allsky or allsky_stereo), long_edge (64–8192), roll_deg (±360).
        For an existing canvas set input_space=canvas and omit projection options. Optional output-sized
        meteor_layers=[{id,path}], sky_mask (nonzero allows sky), placement={reference_size:[w,h],
        offsets:{id:[dx,dy]},clip_to_coverage:true}. Positive offsets go right/down; black is transparent.
        """
        from .allsky_render import render
        return result("allsky", render(request, policy))

    @tool("meteor-frames")
    def review_meteor_frames(page: dict[str, Any]) -> CallToolResult:
        """Recompute frame priorities on one argo_frames page, including empty and failed frames."""
        return result("meteor-frames", service.review_frames(page))

    @tool("meteor-review")
    def review_meteor_candidates(page: dict[str, Any], margin: float = 0.05) -> CallToolResult:
        """Rank one Argo candidates JSON page. Never reads photos or edits a project."""
        return result("meteor-review", service.review_page(page, margin))

    @tool("meteor-evaluate")
    def evaluate_meteors(batch: dict[str, Any]) -> CallToolResult:
        """Score annotated frames from argo_evaluate.data.batch. Each frame has frame_id, size [w,h], truth, detected and reviewed xywh lists."""
        from .review_metrics import evaluate_labels
        return result("meteor-evaluate", evaluate_labels(batch))

    @tool("mask-edit", writes=True)
    def edit_sky_mask(request: dict[str, Any]) -> CallToolResult:
        """Use source PNG/JPEG and actions, e.g. [{op:paint,points:[[x,y]],diameter:12,value:true}]. Also invert, undo, redo. Optional output must be a new PNG."""
        return result("mask-edit", service.edit_mask(request, policy))

    @tool("workflows")
    def list_workflows() -> CallToolResult:
        """List built-in workflows, required inputs and available routes."""
        return result("workflows", service.list_workflows(registered))

    @tool("schema")
    def get_workflow_schema(workflow: str, routes: dict[str, str] | None = None,
                            include_advanced: bool = False) -> CallToolResult:
        """Get the JSON request schema for a built-in workflow and selected routes."""
        return result("schema", service.workflow_schema(
            workflow, routes, include_advanced=include_advanced, policy=policy, workflow_file=workflow_path(workflow)))

    @tool("settings.list")
    def list_settings() -> CallToolResult:
        """Read global settings and ranges. Paths are hidden. Use workflow schema for run overrides."""
        return result("settings.list", {**service.list_settings(public=True), "writable": sorted(settings)})

    if settings:
        @tool("settings.set", writes=True)
        def set_setting(key: str, value: Any = None, enabled: bool = True) -> CallToolResult:
            """Persist an explicitly authorized non-path setting. Ask the user first. Disable with enabled=false and omit value."""
            return result("settings.set", service.set_public_setting(settings, key, value, enabled, policy=policy))

    @tool("check")
    def check_inputs(inputs: dict[str, Any], workflow: str | None = None,
                     deep: bool = False) -> CallToolResult:
        """Inspect named image sets such as fnames. Deep mode decodes every frame."""
        data, warnings = service.check_inputs(inputs, policy, workflow=workflow, deep=deep, workflow_file=workflow_path(workflow))
        return result("check", data, warnings=warnings)

    @tool("plan")
    def plan_run(request: dict[str, Any], overwrite: bool = False,
                 mkdir: bool = False, skip_unreadable: bool = False) -> CallToolResult:
        """Validate workflow, inputs, routes and configs. Check data.runnable and problems."""
        job = build(request)
        data, _ = service.plan_run(job, overwrite=overwrite, mkdir=mkdir,
                                   skip_unreadable=skip_unreadable)
        return result("plan", data, warnings=data.pop("warnings"),
                      next_tools=["start_run"] if data["runnable"] else [])

    @tool("run", writes=True)
    def start_run(request: dict[str, Any], preflight: Literal["stop", "apply", "ignore"] = "stop",
                  overwrite: bool = False, mkdir: bool = False, skip_unreadable: bool = False,
                  timeout_s: float | None = None) -> CallToolResult:
        """Start a background job with the planned request. Use get_run to check completion."""
        if timeout_s is not None and (not math.isfinite(timeout_s) or timeout_s <= 0):
            raise service.ServiceError("INVALID_VALUE", "timeout_s 应为正数", field="timeout_s")
        job = build(request)
        options = service.RunOptions(preflight=preflight, overwrite=overwrite, mkdir=mkdir,
                                     skip_unreadable=skip_unreadable, timeout_s=timeout_s)
        return result("run", service.start_job(job, options, policy), next_tools=["get_run"])

    @tool("jobs.list")
    def list_jobs(limit: int = 20) -> CallToolResult:
        """Find recent jobs with the same allowed roots. Use get_run for details. Limit 1–100."""
        return result("jobs.list", service.list_jobs(limit, policy=policy), next_tools=["get_run"])

    @tool("jobs.events")
    def get_run_events(job_id: str, cursor: int = 0, limit: int = 50) -> CallToolResult:
        """Read a bounded batch of job events. Resume at next_cursor, check get_run for the terminal state."""
        return result("jobs.events", service.job_events(job_id, cursor, limit, policy=policy))

    @tool("jobs.status")
    def get_run(job_id: str, wait_s: float = 0, detail: str = "full") -> CallToolResult:
        """Poll for up to 30 seconds. Use detail=summary for counts, warnings and first failure."""
        if not 0 <= wait_s <= 30:
            raise service.ServiceError("INVALID_VALUE", "wait_s 应在 0 到 30 之间", field="wait_s")
        return result("jobs.status", service.job_status(job_id, wait_s, policy=policy, detail=detail))

    @tool("jobs.cancel", writes=True)
    def cancel_run(job_id: str) -> CallToolResult:
        """Request cancellation of a job started with the same allowed roots."""
        return result("jobs.cancel", service.cancel_job(job_id, policy=policy))

    @tool("preview")
    def preview_image(path: str, max_edge: int = 1536, crop: list[int] | None = None,
                      stretch: Literal["none", "auto"] = "none") -> CallToolResult:
        """Return JPEG and statistics. Optional crop is [x,y,width,height] in source pixels."""
        if max_edge > 2048:
            raise service.ServiceError("INVALID_VALUE", "MCP 预览长边上限为 2048", field="max_edge")
        jpeg, data = service.render_preview(path, max_edge=max_edge, crop=crop,
                                            stretch=stretch, policy=policy)
        return result("preview", data, jpeg=jpeg)

    @tool("mask", writes=True)
    def create_sky_mask(image: str, output: str, threshold: float = 0.5,
                        invert: bool = False) -> CallToolResult:
        """Save a new PNG mask (white sky unless inverted) and return overlay and sky ratio."""
        overlays = []
        data, warnings = service.create_mask(image, output, threshold=threshold, invert=invert,
                                             policy=policy, preview_callback=overlays.append)
        return result("mask", data, warnings=warnings, jpeg=overlays[0])

    @tool("doctor")
    def diagnose() -> CallToolResult:
        """Report runtime capabilities, model availability and local dependency warnings."""
        data, warnings = service.diagnose()
        return result("doctor", data, warnings=warnings)

    @tool("seam-check")
    def check_seam(request: dict[str, Any]) -> CallToolResult:
        """Measure local ground shift between two co-projected layers. Supply images and options.roi_xywh."""
        return result("seam-check", service.sequence("seam-check", request, policy))

    @tool("radiant-check")
    def check_radiant(request: dict[str, Any]) -> CallToolResult:
        """Compare main-image positions, sky overlap and calibrated ICRS directions.
        Use options.detections, geometry, reference_xy, main_image, sky_reference.
        For display coordinates supply composition with optional display_crop_xywh and display_size.
        Compare background_frame_ids for candidate_ids. Missing evidence is unknown. Never auto-delete candidates."""
        return result("radiant-check", service.sequence("radiant-check", request, policy))

    @tool("sequence-report")
    def report_sequence(request: dict[str, Any]) -> CallToolResult:
        """Map full sequence-run replies in options.runs to the ordered images.
        Reports time breaks, deliveries and possible duplicates. Never merges or removes targets."""
        return result("sequence-report", service.sequence("sequence-report", request, policy))

    @tool("sequence-check")
    def check_sequence(request: dict[str, Any]) -> CallToolResult:
        """Check local image headers, unfinished downloads, time gaps and focal conflicts.
        Inputs: images (directory or list), options, summary.
        """
        return result("sequence-check", service.sequence("sequence-check", request, policy))

    @tool("alignment-probe")
    def probe_alignment(request: dict[str, Any]) -> CallToolResult:
        """Try up to four camera settings on a limited star sample. Set options.source_start for
        a contiguous slice and include_names=true to return basenames. Check status and pairs.
        Inputs: images (directory or list), options, summary.
        """
        return result("alignment-probe", service.sequence("alignment-probe", request, policy))

    @tool("sequence-review")
    def review_sequence(request: dict[str, Any]) -> CallToolResult:
        """Review detections for recurring positions, motion and optical artifacts.
        Set pixel_budget and supply ordered images for RAW or raster evidence.
        Inputs: images (directory or list), options, summary.
        """
        return result("sequence-review", service.sequence("sequence-review", request, policy))

    @tool("background-rank")
    def rank_backgrounds(request: dict[str, Any]) -> CallToolResult:
        """Score backgrounds with thumbnails and optional normalized projected boxes.
        Inputs: images (directory or list), options, summary.
        """
        return result("background-rank", service.sequence("background-rank", request, policy))

    @tool("export-batch", writes=True)
    def export_batch(request: dict[str, Any]) -> CallToolResult:
        """Export a single rendered image to a new folder. Set options.resume to verify existing files.
        Inputs: images (one path in a list), output, options, summary.
        """
        return result("export-batch", service.sequence("export-batch", request, policy))

    @tool("sequence-run", writes=True)
    def run_sequence(request: dict[str, Any]) -> CallToolResult:
        """Run or resume validated sequence stages. Use stages, output and optional plan, resume and source.
        Stage names: seam-check, radiant-check, sequence-check, alignment-probe, sequence-review, background-rank, render, export-batch.
        """
        return result("sequence-run", service.sequence("sequence-run", request, policy))

    return server


def serve(policy: service.PathPolicy, *, workflow_files=(), allowed_settings=()) -> None:
    create_server(policy, workflow_files=workflow_files, allowed_settings=allowed_settings).run(transport="stdio")
