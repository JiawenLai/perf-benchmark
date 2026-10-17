import createPlotlyComponent from "react-plotly.js/factory";
import PlotlyURL from "plotly.js-basic-dist-min?url";
import { lazy } from "react";
import type Plotly from "plotly.js";

// Shared by time and final-result charts; one local vendor load per document.
const Graph = lazy(async () => {
  await new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = PlotlyURL;
    script.onload = () => resolve();
    script.onerror = () =>
      reject(new Error("图表文件加载失败，请刷新页面重试。"));
    document.head.append(script);
  });
  return {
    default: createPlotlyComponent(
      (window as Window & { Plotly: typeof Plotly }).Plotly,
    ),
  };
});

export default Graph;
