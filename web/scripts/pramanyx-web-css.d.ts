/** The app's stylesheet for its components drawn outside it, built by `coworker/webcss.mjs` and given to a bundle as
 *  text (`scripts/build-app-table.sh`, `coworker/build.sh`). */
declare module "pramanyx-web-css" {
  const css: string;
  export default css;
}
