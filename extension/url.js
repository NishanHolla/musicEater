function cleanYouTubeUrl(raw) {
  try {
    const url = new URL(raw);
    const host = (url.hostname || "").replace(/^www\./, "");
    const parts = url.pathname.split("/").filter(Boolean);

    if (host === "youtu.be" && parts[0]) {
      return `https://www.youtube.com/watch?v=${parts[0]}`;
    }

    if (!host.endsWith("youtube.com")) return null;

    if (parts[0] === "shorts" && parts[1]) {
      return `https://www.youtube.com/watch?v=${parts[1]}`;
    }
    if (parts[0] === "live" && parts[1]) {
      return `https://www.youtube.com/watch?v=${parts[1]}`;
    }
    if (parts[0] === "embed" && parts[1]) {
      return `https://www.youtube.com/watch?v=${parts[1]}`;
    }

    const videoId = url.searchParams.get("v");
    if (videoId) {
      return `https://www.youtube.com/watch?v=${videoId}`;
    }
    return null;
  } catch (error) {
    return null;
  }
}
