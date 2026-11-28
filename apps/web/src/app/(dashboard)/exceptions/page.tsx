import { redirect } from "next/navigation";

/** Exceptions now sit at the top of Today (R2.1). */
export default function ExceptionsPage() {
  redirect("/today#attention");
}
