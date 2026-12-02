import { NextRequest } from "next/server";
import { courseProxy } from "@/lib/server/course-workspace";

export const dynamic = "force-dynamic";
export function GET(request: NextRequest) {
  return courseProxy(request, "REVIEWER", "/api/v1/ops/course-completions", true);
}
export const POST = GET;
