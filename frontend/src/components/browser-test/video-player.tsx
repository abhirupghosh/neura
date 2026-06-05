"use client";

interface VideoPlayerProps {
  src: string;
}

const EMPTY_CAPTIONS_TRACK = "data:text/vtt,WEBVTT%0A%0A";

export function VideoPlayer({ src }: VideoPlayerProps) {
  return (
    <div className="rounded-lg overflow-hidden border bg-foreground">
      <video controls className="w-full max-h-[480px]" preload="metadata">
        <source src={src} type="video/webm" />
        <track
          kind="captions"
          label="No captions available"
          src={EMPTY_CAPTIONS_TRACK}
          srcLang="en"
        />
        Your browser does not support the video tag.
      </video>
    </div>
  );
}
