(() => {
  const video = document.getElementById("video");
  if (!video) return;

  video.addEventListener("error", () => {
    const box = document.getElementById("play-error");
    if (box) box.textContent = "This browser could not play the local video file.";
  });

  const radios = [...document.querySelectorAll('input[name="caption-source"]')];
  if (!radios.length) {
    showDefaultTrack(video);
    return;
  }

  for (const radio of radios) {
    radio.addEventListener("change", () => {
      if (!radio.checked) return;
      setCaption(video, radio.dataset.src || "");
      const url = new URL(window.location.href);
      if (radio.value) url.searchParams.set("source", radio.value);
      else url.searchParams.delete("source");
      history.replaceState(null, "", url);
    });
  }

  const chosen = radios.find((radio) => radio.checked) || radios[0];
  setCaption(video, chosen.dataset.src || "");
})();

function showDefaultTrack(video) {
  const track = video.querySelector("track");
  if (!track) return;
  const apply = () => {
    if (track.track) track.track.mode = "showing";
  };
  track.addEventListener("load", apply);
  apply();
}

function setCaption(video, src) {
  const time = video.currentTime || 0;
  const paused = video.paused;
  for (const track of [...video.querySelectorAll("track")]) track.remove();
  for (const textTrack of video.textTracks) textTrack.mode = "disabled";
  if (!src) return;
  const track = document.createElement("track");
  track.kind = "captions";
  track.src = src;
  track.srclang = "en";
  track.label = "English";
  track.default = true;
  const show = () => {
    if (track.track) track.track.mode = "showing";
    if (Math.abs((video.currentTime || 0) - time) > 0.25) video.currentTime = time;
    if (!paused) video.play().catch(() => {});
  };
  track.addEventListener("load", show);
  video.appendChild(track);
  show();
}
