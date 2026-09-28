import React, { useState, useEffect, useCallback, useRef } from 'react';
import { Flow } from 'flow-sdk';
import JSZip from 'jszip';
import { StoryItem, VideoModelType, LogEntry, VideoDuration } from './types';
import { SectionLabel, PillButton, FieldDropdown, DragNumberField, ChoiceGroup } from './components/Primitives';
import { StoryCard } from './components/StoryCard';
export default function App() {
  const [items, setItems] = useState<StoryItem[]>([]);
  const [model, setModel] = useState<VideoModelType>('Veo 3.1 - Fast');
  const [aspectRatio, setAspectRatio] = useState<'16:9' | '9:16'>('16:9');
  const [resolution, setResolution] = useState<'360p' | '720p'>('720p');
  const [duration, setDuration] = useState<VideoDuration>(8);
  const [threads, setThreads] = useState<number>(1);
  
  // Controls
  const [startIndex, setStartIndex] = useState(1);
  const [endIndex, setEndIndex] = useState(0);
  const [isProcessing, setIsProcessing] = useState(false);
  const stopRequested = useRef(false);
  // Download State
  const [isDownloadingAll, setIsDownloadingAll] = useState(false);
  // Logs
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const logsEndRef = useRef<HTMLDivElement>(null);
  // Inject Global Styles
  useEffect(() => {
    const id = 'flow-design-system-css';
    if (document.getElementById(id)) return;
    const style = document.createElement('style');
    style.id = id;
    style.textContent = `
      .dark-scrollbar { scrollbar-width: thin; scrollbar-color: #595959 transparent; }
      .dark-scrollbar::-webkit-scrollbar { width: 4px; }
      .dark-scrollbar::-webkit-scrollbar-track { background: transparent; }
      .dark-scrollbar::-webkit-scrollbar-thumb { background: #595959; border-radius: 9999px; }
      @keyframes dropdown-enter { from { opacity: 0; transform: scale(0.95) translateY(-5px); } to { opacity: 1; transform: scale(1) translateY(0); } }
      .animate-dropdown { animation: dropdown-enter 0.1s ease-out forwards; }
      html, body, #root { margin: 0; padding: 0; width: 100%; height: 100%; background: #0e0e0e; color: white; font-family: 'Google Sans Text', 'Google Sans', sans-serif; letter-spacing: 0.1px; -webkit-font-smoothing: antialiased; }
    `;
    document.head.appendChild(style);
  }, []);
  const addLog = (message: string, type: LogEntry['type'] = 'info') => {
    const newLog: LogEntry = {
      id: Math.random().toString(36).substr(2, 9),
      timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
      message,
      type
    };
    setLogs(prev => [...prev.slice(-49), newLog]);
  };
  useEffect(() => {
    logsEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [logs]);
  // Adjust resolution options based on model
  useEffect(() => {
    if (model.startsWith('Veo')) {
      setResolution('720p');
    }
  }, [model]);
  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    addLog(`Đang đọc file CSV: ${file.name}`);
    try {
      const text = await file.text();
      parseCSV(text);
    } catch (err) {
      addLog('Không thể đọc file CSV. Vui lòng thử lại.', 'error');
    }
    e.target.value = '';
  };
  const parseCSV = (csvText: string) => {
    const lines = csvText.split(/\r?\n/).filter(line => line.trim() !== '');
    if (lines.length < 2) {
      addLog('File CSV trống hoặc không đúng định dạng.', 'error');
      return;
    }
    const headers = lines[0].split(',').map(h => h.trim().toLowerCase());
    const assetIdx = headers.indexOf('asset_id');
    const typeIdx = headers.indexOf('itemtype');
    const queryIdx = headers.indexOf('visual_query');
    if (assetIdx === -1 || typeIdx === -1 || queryIdx === -1) {
      addLog('Thiếu các cột bắt buộc: asset_id, itemType, visual_query', 'error');
      return;
    }
    const newItems: StoryItem[] = [];
    
    for (let i = 1; i < lines.length; i++) {
      const row = lines[i].match(/(".*?"|[^",\s]+)(?=\s*,|\s*$)/g);
      if (!row || row.length <= Math.max(assetIdx, typeIdx, queryIdx)) continue;
      const clean = (val: string) => val ? val.replace(/^"|"$/g, '').trim() : '';
      
      const assetId = clean(row[assetIdx]);
      const itemType = clean(row[typeIdx]);
      const visualQuery = clean(row[queryIdx]);
      if (itemType.toLowerCase() === 'veo3') {
        newItems.push({
          id: `item-${i}-${Date.now()}`,
          assetId: assetId,
          prompt: visualQuery,
          status: 'idle'
        });
      }
    }
    
    if (newItems.length === 0) {
      addLog('Không tìm thấy dòng nào có itemType là "veo3".', 'warning');
      return;
    }
    setItems(newItems);
    setEndIndex(newItems.length);
    setStartIndex(1);
    addLog(`Đã tải ${newItems.length} dòng hợp lệ từ CSV.`, 'success');
  };
  const generateSingle = async (item: StoryItem) => {
    setItems(prev => prev.map(i => i.id === item.id ? { ...i, status: 'generating' } : i));
    try {
      const options: any = {
        prompt: item.prompt,
        modelDisplayName: model,
        aspectRatio: aspectRatio,
        durationSeconds: duration,
      };
      if (resolution === '360p') {
        options.resolution = '360p';
      }
      const result = await Flow.generate.video(options);
      setItems(prev => prev.map(i => i.id === item.id ? { 
        ...i, 
        status: 'completed', 
        generatedVideo: {
          base64: result.base64,
          mimeType: result.mimeType,
          mediaId: result.mediaId
        } 
      } : i));
      return true;
    } catch (error: any) {
      console.error(error);
      addLog(`Lỗi tại ${item.assetId}: ${error.message || 'Không xác định'}`, 'error');
      setItems(prev => prev.map(i => i.id === item.id ? { ...i, status: 'error' } : i));
      return false;
    }
  };
  const handleStart = async () => {
    if (items.length === 0) {
      addLog('Vui lòng chọn file CSV trước.', 'warning');
      return;
    }
    setIsProcessing(true);
    stopRequested.current = false;
    addLog(`Bắt đầu tạo video (${threads} luồng, ${resolution}, ${duration}s) từ dòng ${startIndex} đến ${endIndex}...`, 'info');
    const effectiveEndIndex = Math.min(endIndex, items.length);
    const queue = Array.from({ length: effectiveEndIndex - (startIndex - 1) }, (_, i) => startIndex - 1 + i);
    let currentIndex = 0;
    
    // Hàm worker để xử lý queue
    const runWorker = async () => {
      while (currentIndex < queue.length && !stopRequested.current) {
        const itemIdx = queue[currentIndex++];
        const item = items[itemIdx];
        
        if (!item) continue;
        if (item.generatedVideo && item.status === 'completed') {
          addLog(`Bỏ qua ${item.assetId} (Đã có video)`);
          continue;
        }
        addLog(`Đang xử lý ${item.assetId}...`);
        const success = await generateSingle(item);
        
        if (success) {
          addLog(`Hoàn thành video ${item.assetId}`, 'success');
        } else {
          addLog(`Thất bại tại ${item.assetId}`, 'error');
          // Không break ở đây để các luồng khác vẫn tiếp tục nếu còn hàng đợi
        }
      }
    };
    // Chạy các luồng song song
    const workerPromises = Array.from({ length: Math.min(threads, queue.length) }, () => runWorker());
    await Promise.all(workerPromises);
    setIsProcessing(false);
    if (stopRequested.current) {
      addLog('Người dùng đã yêu cầu dừng.', 'warning');
    } else {
      addLog('Hoàn tất tiến trình batch!', 'success');
    }
  };
  const handleStop = () => {
    stopRequested.current = true;
    addLog('Đang chờ hoàn thành các tác vụ hiện tại để dừng...', 'warning');
  };
  const handleBulkDownload = async () => {
    const completedItems = items.filter(i => i.generatedVideo);
    if (completedItems.length === 0) {
      addLog('Chưa có video nào để tải.', 'warning');
      return;
    }
    setIsDownloadingAll(true);
    addLog(`Đang nén ${completedItems.length} video với tên asset_id...`);
    try {
      const zip = new JSZip();
      completedItems.forEach((item) => {
        if (!item.generatedVideo) return;
        const fileName = `${item.assetId}.mp4`;
        zip.file(fileName, item.generatedVideo.base64, { base64: true });
      });
      const blob = await zip.generateAsync({ type: 'blob' });
      const reader = new FileReader();
      
      reader.onload = async () => {
        const base64 = (reader.result as string).split(',')[1];
        await Flow.download({
          base64,
          mimeType: 'application/zip',
          filename: `batch_veo3_${Date.now()}.zip`
        });
        addLog('Đã tải file ZIP thành công!', 'success');
      };
      reader.readAsDataURL(blob);
    } catch (error) {
      addLog('Lỗi khi nén file.', 'error');
      console.error(error);
    } finally {
      setIsDownloadingAll(false);
    }
  };
  const isOmni = model === 'Omni 1.1 Flash';
  return (
    <div className="flex h-screen w-screen bg-[#0e0e0e] overflow-hidden text-white/90">
      {/* Left Panel */}
      <div className="w-[320px] border-r border-white/10 flex flex-col h-full shrink-0 bg-[#0e0e0e]">
        <div className="flex flex-col gap-[16px] p-[12px] py-[14px] flex-1 overflow-y-auto dark-scrollbar">
          
          <div className="flex flex-col gap-1.5">
            <SectionLabel>Tệp kịch bản (CSV)</SectionLabel>
            <div className="relative group w-full">
              <input 
                type="file" 
                accept=".csv" 
                onChange={handleFileChange}
                className="absolute inset-0 opacity-0 cursor-pointer z-10"
              />
              <div className="border border-[#595959] group-hover:border-[#7a7a7a] rounded-xl p-2.5 flex items-center gap-3 transition-colors bg-white/5">
                <div className="w-8 h-8 rounded-lg bg-white/10 flex items-center justify-center">
                  <span className="material-symbols-outlined text-[18px] text-white/60">csv</span>
                </div>
                <div className="flex flex-col min-w-0">
                  <span className="text-[11px] font-medium text-white/80 truncate">Tải lên file .csv</span>
                  <span className="text-[9px] text-white/30 uppercase tracking-wider">veo3, visual_query</span>
                </div>
              </div>
            </div>
          </div>
          <div className="flex flex-col gap-1.5">
            <SectionLabel>Cấu hình Video</SectionLabel>
            <div className="grid grid-cols-3 gap-1">
              <FieldDropdown 
                label="Model" 
                value={model.replace('Veo 3.1 - ', '')} 
                options={['Veo 3.1 - Quality', 'Veo 3.1 - Fast', 'Veo 3.1 - Lite', 'Omni 1.1 Flash']} 
                onChange={(v) => setModel(v as VideoModelType)} 
              />
              <FieldDropdown 
                label="Tỷ lệ" 
                value={aspectRatio} 
                options={['16:9', '9:16']} 
                onChange={(v) => setAspectRatio(v as any)} 
              />
              <FieldDropdown 
                label="Độ phân giải" 
                value={resolution} 
                options={isOmni ? ['360p', '720p'] : ['720p']} 
                onChange={(v) => setResolution(v as any)} 
              />
            </div>
            <div className="flex gap-1 items-stretch">
              <ChoiceGroup 
                className="flex-1"
                value={duration} 
                options={[4, 6, 8, 10]} 
                onChange={(v) => setDuration(v as VideoDuration)}
              />
              <div className="w-16">
                <FieldDropdown 
                  label="" 
                  value={`${threads} luồng`} 
                  options={['1 luồng', '2 luồng', '3 luồng']} 
                  onChange={(v) => setThreads(parseInt(v))} 
                  compact
                />
              </div>
            </div>
          </div>
          <div className="flex flex-col gap-1.5">
            <SectionLabel>Phạm vi xử lý</SectionLabel>
            <div className="grid grid-cols-2 gap-1">
              <DragNumberField 
                label="Bắt đầu" 
                value={startIndex} 
                min={1} 
                max={items.length || 1} 
                onChange={setStartIndex} 
                suffix=""
              />
              <DragNumberField 
                label="Kết thúc" 
                value={endIndex} 
                min={0} 
                max={items.length} 
                onChange={setEndIndex} 
                suffix=""
              />
            </div>
          </div>
          <div className="flex flex-col gap-1.5 flex-1 min-h-0">
            <div className="flex items-center justify-between px-2">
              <SectionLabel>Nhật ký</SectionLabel>
              <button 
                onClick={handleBulkDownload}
                disabled={isDownloadingAll || items.filter(i => i.generatedVideo).length === 0}
                className="text-[10px] text-white/40 hover:text-white transition-colors flex items-center gap-1 disabled:opacity-20"
              >
                <span className="material-symbols-outlined text-[14px]">{isDownloadingAll ? 'sync' : 'download'}</span>
                Tải ZIP video
              </button>
            </div>
            <div className="flex-1 bg-black/40 border border-[#595959] rounded-xl overflow-hidden flex flex-col">
              <div className="flex-1 overflow-y-auto p-2 font-mono text-[9px] space-y-1 dark-scrollbar">
                {logs.length === 0 && <div className="text-white/10 italic">Sẵn sàng...</div>}
                {logs.map(log => (
                  <div key={log.id} className="leading-normal flex gap-1.5">
                    <span className="text-white/20 shrink-0">{log.timestamp.split(':')[1]}:{log.timestamp.split(':')[2]}</span>
                    <span className={
                      log.type === 'error' ? 'text-red-400' : 
                      log.type === 'success' ? 'text-green-400' : 
                      log.type === 'warning' ? 'text-yellow-400' : 'text-white/60'
                    }>
                      {log.message}
                    </span>
                  </div>
                ))}
                <div ref={logsEndRef} />
              </div>
            </div>
          </div>
        </div>
        <div className="p-[12px] flex flex-col border-t border-white/10 bg-[#0e0e0e]">
          {!isProcessing ? (
            <PillButton 
              variant="solid" 
              onClick={handleStart}
              disabled={items.length === 0}
              icon={<span className="material-symbols-outlined text-[20px]">play_circle</span>}
            >
              Chạy batch
            </PillButton>
          ) : (
            <PillButton 
              variant="filled" 
              className="!bg-red-500/20 !text-red-400 !border-red-500/40 border"
              onClick={handleStop}
              icon={<span className="material-symbols-outlined text-[20px] animate-pulse">stop_circle</span>}
            >
              Dừng
            </PillButton>
          )}
        </div>
      </div>
      {/* Main View */}
      <div className="flex-1 h-full overflow-y-auto dark-scrollbar p-6 bg-[#0a0a0a]">
        {items.length === 0 ? (
          <div className="h-full flex flex-col items-center justify-center opacity-10 gap-4">
            <span className="material-symbols-outlined text-[80px]">table_view</span>
            <div className="text-center">
              <p className="text-lg font-medium">Chưa có dữ liệu CSV</p>
              <p className="text-sm">Tải lên file CSV: asset_id, itemType, visual_query</p>
            </div>
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-2 xl:grid-cols-3 gap-6 max-w-[1400px] mx-auto pb-10">
            {items.map((item) => (
              <StoryCard 
                key={item.id} 
                item={item} 
                onGenerate={() => generateSingle(item)} 
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}