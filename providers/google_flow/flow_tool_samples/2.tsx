import React, { useState, useRef, useEffect } from 'react';
import { StoryItem } from '../types';
import { PillButton } from './Primitives';
import { Flow } from 'flow-sdk';
interface StoryCardProps {
  item: StoryItem;
  onGenerate: () => void;
}
export const StoryCard: React.FC<StoryCardProps> = ({ item, onGenerate }) => {
  const [isDownloading, setIsDownloading] = useState(false);
  const videoRef = useRef<HTMLVideoElement>(null);
  const [videoUrl, setVideoUrl] = useState<string | null>(null);
  useEffect(() => {
    if (item.generatedVideo) {
      const bytes = Uint8Array.from(atob(item.generatedVideo.base64), c => c.charCodeAt(0));
      const blob = new Blob([bytes], { type: item.generatedVideo.mimeType });
      const url = URL.createObjectURL(blob);
      setVideoUrl(url);
      return () => URL.revokeObjectURL(url);
    } else {
      setVideoUrl(null);
    }
  }, [item.generatedVideo]);
  const handleDownload = async () => {
    if (!item.generatedVideo) return;
    setIsDownloading(true);
    try {
      await Flow.download({
        base64: item.generatedVideo.base64,
        mimeType: item.generatedVideo.mimeType,
        filename: `${item.assetId}.mp4`
      });
    } finally {
      setTimeout(() => setIsDownloading(false), 1500);
    }
  };
  return (
    <div className="bg-[#141414] border border-white/10 rounded-2xl overflow-hidden flex flex-col group transition-all hover:border-white/20 shadow-lg">
      {/* Media Preview Area */}
      <div className="relative aspect-video bg-[#0a0a0a] overflow-hidden flex items-center justify-center">
        {videoUrl ? (
          <video 
            ref={videoRef}
            src={videoUrl}
            className="w-full h-full object-cover transition-transform duration-500 group-hover:scale-[1.02]"
            controls
            playsInline
          />
        ) : (
          <div className="flex flex-col items-center gap-3 opacity-20 group-hover:opacity-30 transition-opacity">
            {item.status === 'generating' ? (
              <div className="flex flex-col items-center gap-4">
                <div className="w-8 h-8 border-2 border-white/20 border-t-white rounded-full animate-spin" />
                <span className="text-[9px] font-bold tracking-[1px] uppercase animate-pulse">Generating...</span>
              </div>
            ) : (
              <>
                <span className="material-symbols-outlined text-[48px]">movie</span>
                <span className="text-[10px] font-medium tracking-[2px] uppercase">Video Ready</span>
              </>
            )}
          </div>
        )}
        {/* Asset ID Badge */}
        <div className="absolute top-3 left-3 z-10 bg-black/60 backdrop-blur-md border border-white/10 px-2 py-0.5 rounded-lg text-[10px] font-bold text-white/80 select-none max-w-[150px] truncate">
          ID: {item.assetId}
        </div>
        {/* Action Overlay */}
        {item.generatedVideo && (
          <div className="absolute inset-0 bg-black/40 opacity-0 group-hover:opacity-100 transition-opacity flex items-center justify-center gap-3 backdrop-blur-[2px] pointer-events-none group-hover:pointer-events-auto">
            <PillButton 
              className="!w-auto px-4"
              variant="solid" 
              onClick={handleDownload}
              icon={<span className="material-symbols-outlined text-[18px]">{isDownloading ? 'done' : 'download'}</span>}
            >
              {isDownloading ? 'Saved' : 'Tải video'}
            </PillButton>
            <PillButton 
              className="!w-auto px-4"
              variant="outline" 
              onClick={onGenerate}
              icon={<span className="material-symbols-outlined text-[18px]">refresh</span>}
            >
              Tạo lại
            </PillButton>
          </div>
        )}
      </div>
      {/* Content Area */}
      <div className="p-4 flex flex-col gap-4">
        <div className="flex flex-col gap-1.5 bg-black/20 p-2.5 rounded-xl border border-white/5">
          <span className="text-[9px] font-bold text-white/20 tracking-[1px] uppercase px-1">Visual Query (Prompt)</span>
          <p className="text-[11px] text-white/70 leading-snug line-clamp-3 px-1 italic">
            {item.prompt || "Chưa có prompt..."}
          </p>
        </div>
        {!item.generatedVideo && item.status !== 'generating' && (
          <PillButton onClick={onGenerate} variant="filled" className="mt-1" icon={<span className="material-symbols-outlined text-[16px]">movie_edit</span>}>
            Tạo video ngay
          </PillButton>
        )}
      </div>
    </div>
  );
};