import { NextRequest } from "next/server";
import { courseProxy } from "@/lib/server/course-workspace";

export const dynamic = "force-dynamic";
export async function GET(request: NextRequest, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  const sync = request.nextUrl.searchParams.get("sync") === "1" ? "?sync=1" : "";
  return courseProxy(request, "LEARNER", "/api/v1/me/academy-results/" + encodeURIComponent(id) + sync);
}
