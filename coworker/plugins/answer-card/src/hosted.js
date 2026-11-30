/**
 * Said before any of the web app's modules load (this is the card's first import): this page is the coworker's, not the
 * app's. The app's API layer, which the card's web components bring with them, then leaves the page's `fetch` alone — in
 * the app it wraps it, for the 402 and 428 modals that only the app has (`web/lib/hostRoot.ts`, `hostedElsewhere`).
 */
import { HOSTED_MARK } from "@/lib/hostRoot";

if (typeof window !== "undefined") window[HOSTED_MARK] = true;
