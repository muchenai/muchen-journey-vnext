import { NextRequest } from "next/server";
import { courseProxy } from "@/lib/server/course-workspace";

export const dynamic = "force-dynamic";
export function GET(request: NextRequest) {
  return courseProxy(request, "LEARNER", "/api/v1/me/academy-homework", false, true);
}
export const POST = GET;
