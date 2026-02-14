import { useState, useEffect, useCallback } from "react";
import { motion } from "framer-motion";
import { Crop, RotateCcw, Box, ChevronDown, ChevronUp } from "lucide-react";
import { Slider } from "@/components/ui/slider";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";

export default function ROIPanel({ 
  roiEnabled, 
  setRoiEnabled, 
  roiValues, 
  setRoiValues,
  stackDimensions 
}) {
  const [isOpen, setIsOpen] = useState(true);
  
  const handleRangeChange = useCallback((axis, values) => {
    setRoiValues(prev => ({
      ...prev,
      [axis]: values
    }));
  }, [setRoiValues]);

  const handleReset = useCallback(() => {
    setRoiValues({
      x: [0, 100],
      y: [0, 100],
      z: [0, 100]
    });
  }, [setRoiValues]);

  // Calculate approximate pixel dimensions based on percentages
  const getPixelRange = (axis, values) => {
    if (!stackDimensions) return { start: 0, end: 0 };
    const dimMap = { x: 2, y: 1, z: 0 };
    const dim = stackDimensions[dimMap[axis]] || 100;
    return {
      start: Math.round(dim * values[0] / 100),
      end: Math.round(dim * values[1] / 100)
    };
  };

  const getRoiVolume = () => {
    const xRange = roiValues.x[1] - roiValues.x[0];
    const yRange = roiValues.y[1] - roiValues.y[0];
    const zRange = roiValues.z[1] - roiValues.z[0];
    return ((xRange * yRange * zRange) / 1000000 * 100).toFixed(1);
  };

  return (
    <div className="p-4 rounded-lg bg-secondary/30 border border-white/5">
      <Collapsible open={isOpen} onOpenChange={setIsOpen}>
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-lg bg-blue-500/10">
              <Crop className="w-4 h-4 text-blue-400" />
            </div>
            <div>
              <Label className="text-foreground font-medium">3D Region of Interest (ROI)</Label>
              <p className="text-xs text-muted-foreground">
                Crop to analyze specific volume region
              </p>
            </div>
          </div>
          
          <div className="flex items-center gap-3">
            <Switch
              checked={roiEnabled}
              onCheckedChange={setRoiEnabled}
              data-testid="roi-enabled-switch"
            />
            <CollapsibleTrigger asChild>
              <Button variant="ghost" size="sm" className="p-1 h-8 w-8">
                {isOpen ? (
                  <ChevronUp className="w-4 h-4" />
                ) : (
                  <ChevronDown className="w-4 h-4" />
                )}
              </Button>
            </CollapsibleTrigger>
          </div>
        </div>

        <CollapsibleContent className="mt-4 space-y-4">
          {/* ROI Summary */}
          {roiEnabled && (
            <div className="flex items-center gap-4 p-3 rounded-lg bg-blue-500/5 border border-blue-500/20">
              <Box className="w-5 h-5 text-blue-400" />
              <div className="flex-1">
                <p className="text-sm text-foreground">
                  ROI Volume: <span className="font-mono text-blue-400">{getRoiVolume()}%</span> of original
                </p>
                <p className="text-xs text-muted-foreground">
                  Only voxels within this region will be analyzed
                </p>
              </div>
              <Button
                variant="ghost"
                size="sm"
                onClick={handleReset}
                className="gap-1 text-xs"
                data-testid="roi-reset-btn"
              >
                <RotateCcw className="w-3 h-3" />
                Reset
              </Button>
            </div>
          )}

          {/* X Range */}
          <div className="space-y-2">
            <div className="flex justify-between items-center">
              <Label className="text-sm flex items-center gap-2">
                <span className="w-2 h-2 rounded-full bg-red-500" />
                X Range
              </Label>
              <span className="font-mono text-xs text-muted-foreground">
                {roiValues.x[0]}% - {roiValues.x[1]}%
                {stackDimensions && (
                  <span className="text-muted-foreground/60 ml-2">
                    ({getPixelRange('x', roiValues.x).start}-{getPixelRange('x', roiValues.x).end}px)
                  </span>
                )}
              </span>
            </div>
            <Slider
              value={roiValues.x}
              onValueChange={(v) => handleRangeChange('x', v)}
              min={0}
              max={100}
              step={1}
              disabled={!roiEnabled}
              className="[&_[role=slider]]:bg-red-500 [&_[role=slider]]:border-red-500"
              data-testid="roi-x-slider"
            />
          </div>

          {/* Y Range */}
          <div className="space-y-2">
            <div className="flex justify-between items-center">
              <Label className="text-sm flex items-center gap-2">
                <span className="w-2 h-2 rounded-full bg-green-500" />
                Y Range
              </Label>
              <span className="font-mono text-xs text-muted-foreground">
                {roiValues.y[0]}% - {roiValues.y[1]}%
                {stackDimensions && (
                  <span className="text-muted-foreground/60 ml-2">
                    ({getPixelRange('y', roiValues.y).start}-{getPixelRange('y', roiValues.y).end}px)
                  </span>
                )}
              </span>
            </div>
            <Slider
              value={roiValues.y}
              onValueChange={(v) => handleRangeChange('y', v)}
              min={0}
              max={100}
              step={1}
              disabled={!roiEnabled}
              className="[&_[role=slider]]:bg-green-500 [&_[role=slider]]:border-green-500"
              data-testid="roi-y-slider"
            />
          </div>

          {/* Z Range */}
          <div className="space-y-2">
            <div className="flex justify-between items-center">
              <Label className="text-sm flex items-center gap-2">
                <span className="w-2 h-2 rounded-full bg-blue-500" />
                Z Range (Depth)
              </Label>
              <span className="font-mono text-xs text-muted-foreground">
                {roiValues.z[0]}% - {roiValues.z[1]}%
                {stackDimensions && (
                  <span className="text-muted-foreground/60 ml-2">
                    ({getPixelRange('z', roiValues.z).start}-{getPixelRange('z', roiValues.z).end}px)
                  </span>
                )}
              </span>
            </div>
            <Slider
              value={roiValues.z}
              onValueChange={(v) => handleRangeChange('z', v)}
              min={0}
              max={100}
              step={1}
              disabled={!roiEnabled}
              className="[&_[role=slider]]:bg-blue-500 [&_[role=slider]]:border-blue-500"
              data-testid="roi-z-slider"
            />
          </div>

          {/* Quick presets */}
          <div className="flex gap-2 pt-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setRoiValues({ x: [25, 75], y: [25, 75], z: [0, 100] })}
              disabled={!roiEnabled}
              className="text-xs flex-1"
              data-testid="roi-preset-center"
            >
              Center 50%
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setRoiValues({ x: [10, 90], y: [10, 90], z: [10, 90] })}
              disabled={!roiEnabled}
              className="text-xs flex-1"
              data-testid="roi-preset-margin"
            >
              Inner 80%
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setRoiValues({ x: [0, 50], y: [0, 50], z: [0, 100] })}
              disabled={!roiEnabled}
              className="text-xs flex-1"
              data-testid="roi-preset-quadrant"
            >
              Top-Left
            </Button>
          </div>
        </CollapsibleContent>
      </Collapsible>
    </div>
  );
}
