/**
 * `/design-system` default route — redirects to `/design-system/catalog`.
 *
 * Prior to NEURA-533 this page rendered a marketing intro with prose-field
 * cards, a "live snapshot" stats grid, and lens previews. That made the
 * "Catalog" pill in the lens nav land on the wrong surface and forced
 * designers to click through an extra step to reach the actual catalog.
 *
 * The marketing/learning content now lives in `/design-system/docs`
 * (under the existing Schema docs lens). This page performs a
 * server-side redirect so the URL `/design-system` is canonical for
 * "open the catalog".
 */
import { redirect } from "next/navigation";

export default function DesignSystemHomePage() {
  redirect("/design-system/catalog");
}
