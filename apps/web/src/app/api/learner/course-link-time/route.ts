import { NextRequest } from "next/server";
import { courseProxy } from "@/lib/server/course-workspace";

export const dynamic = "force-dynamic";
export function POST(request: NextRequest) {
  return courseProxy(request, "LEARNER", "/api/v1/me/course-link-time");
}
