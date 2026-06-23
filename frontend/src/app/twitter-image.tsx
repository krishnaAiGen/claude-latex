// X/Twitter uses the same preview image as Open Graph. Re-export the generated
// opengraph-image so there's a single source of truth; Next emits the
// twitter:image tags from this route.
export { default, alt, size, contentType } from "./opengraph-image";
