import type { Metadata } from "next";
import LoginClient from "./login-client";

export const metadata: Metadata = {
  title: "Sign in | Neura",
  description: "Sign in to Neura.",
};

export default function LoginPage() {
  return <LoginClient />;
}
