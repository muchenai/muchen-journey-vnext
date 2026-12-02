import { NextRequest, NextResponse } from "next/server";
import { forwardReviewManagement } from "@/lib/server/review-management-json";

export const dynamic = "force-dynamic";
type Context = { params: Promise<{ segments?: string[] }> };
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const base = "/api/v1/review-admin/account-reset/accounts";
const fail = (status: number, error: string) =>
  NextResponse.json({ ok: false, error }, { status, headers: { "Cache-Control": "private, no-store" } });

async function handle(request: NextRequest, context: Context) {
  const { segments = [] } = await context.params;
  if (!segments.length && request.method === "GET") {
    const query = new URLSearchParams({ q: request.nextUrl.searchParams.get("q") ?? "" });
    const offset = request.nextUrl.searchParams.get("offset");
    if (offset !== null) query.set("offset", offset);
    return forwardReviewManagement(request, base + "?" + query);
  }
  const [id, command] = segments;
  if (segments.length === 2 && uuid.test(id)) {
    if (command === "preview" && request.method === "GET") {
      return forwardReviewManagement(request, base + "/" + id + "/preview");
    }
    if (command === "reset" && request.method === "POST") {
      const key = request.headers.get("Idempotency-Key");
      if (!key || !uuid.test(key)) return fail(400, "请重新预览后确认重置。");
      return forwardReviewManagement(request, base + "/" + id + "/reset", key);
    }
  }
  return fail(404, "未找到该操作。");
}

export const GET = handle;
export const POST = handle;
