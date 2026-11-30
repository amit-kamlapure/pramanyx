/**
 * Where a map answer in the coworker's card reads MapLibre, the shapes and the organisation's base map: this page's own
 * server (`lib/index.js`). The map itself is the app's (`web/components/charts/geo/AnswerMap`, drawn by the app's chart
 * card), told this place by `./web.js`.
 */
import { mapHost } from "@/components/charts/geo/mapDrawing";

export { mapLayout, measureOf, type MapRequest, type MapTokens } from "@/components/charts/geo/mapDrawing";

const HERE = "/pramanyx-map";
export const HOST = mapHost({ files: HERE, baseUrl: () => `${HERE}/base`, shapeUrl: (set) => `${HERE}/shapes/${set}.json` });
