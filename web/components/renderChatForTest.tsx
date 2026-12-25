import { render as mount } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ExperienceContext, makeProfile } from "@/lib/profiles";

// Mount the same signed-in profile across rerenders. The production context
// deliberately renders nothing until the session and its grants are resolved.
export function render(children: React.ReactElement, catalog = true) {
  const profile = makeProfile();
  const client = new QueryClient({defaultOptions:{queries:{retry:false}}});
  return mount(children, {wrapper: ({children}) => (
    <ExperienceContext.Provider value={{
      profile, base:profile, actor:"ana", org:"demo", workspace:"default", scope:"demo/ana",
      canAnalyze:true, canWrite:true, canConnect:true, ready:true, managed:true,
      signedIn:true, selected:true, canManage:false, error:"", choices:[],
      allows:tool => catalog || tool !== "catalog", refresh:() => {},
    }}>
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    </ExperienceContext.Provider>
  )});
}
