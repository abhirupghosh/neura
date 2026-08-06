import type { Metadata } from "next";
import { redirect } from "next/navigation";

export const metadata: Metadata = {
  title: "Neura",
  description: "Neura deployment plane — projects, PRs, issues, and agent chat.",
};

export default function Home() {
  redirect("/projects");
}
