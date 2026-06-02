import type { Metadata } from "next";
import { redirect } from "next/navigation";

export const metadata: Metadata = {
  title: "Neura",
  description: "Neura workspace intelligence dashboard.",
};

export default function Home() {
  redirect("/memories");
}
