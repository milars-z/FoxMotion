import { createRoot } from "react-dom/client";
import { App } from "./App";
import { GameStudio } from "./game/GameStudio";
const game = new URLSearchParams(location.search).get("studio") === "game";
createRoot(document.getElementById("root")!).render(game ? <GameStudio /> : <App />);
