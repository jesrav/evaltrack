// Draws one stored file: an image the page holds as the image, and anything
// else as a chip that names it, with a link to its content when the page has
// one. A file is only ever drawn through <img> or offered as a download, so
// nothing in it can run.

import { useContext, useState } from "react";
import {
  formatBinaryLabel,
  isImage,
  type BinaryEnvelope,
} from "../binaryEnvelope";
import { FileUrlContext } from "../files";

interface Props {
  env: BinaryEnvelope;
  /** Describes an image, and stands in for it where it is not shown. */
  alt?: string | null;
  /** `inline` sits in a JSON tree, `block` fills the width of a view. */
  size?: "inline" | "block";
}

export function FileView({ env, alt = null, size = "inline" }: Props) {
  const url = useContext(FileUrlContext)(env);
  // An image the server no longer has, or one that does not decode, falls
  // back to the chip.
  const [broken, setBroken] = useState(false);
  if (url !== null && isImage(env) && !broken) {
    return (
      <figure className={`file-image ${size}`}>
        <img
          src={url}
          alt={alt ?? env.name ?? "image"}
          loading="lazy"
          onError={() => setBroken(true)}
        />
        <figcaption title={`sha256 ${env.sha256}`}>
          {alt ? `${alt} · ` : ""}
          {formatBinaryLabel(env)}
        </figcaption>
      </figure>
    );
  }
  return (
    <span className="file-chip">
      <span className="json-binary" title={`sha256 ${env.sha256}`}>
        {formatBinaryLabel(env)}
      </span>
      {url !== null && (
        <a
          className="file-download"
          href={url}
          download={env.name ?? env.sha256}
        >
          Download
        </a>
      )}
      {alt && url === null && <span className="hint">{alt}</span>}
    </span>
  );
}
