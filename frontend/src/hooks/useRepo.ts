import { useOutletContext } from "react-router-dom";
import type { Repository } from "@/types";

export function useRepo(): Repository {
  return useOutletContext<{ repo: Repository }>().repo;
}
