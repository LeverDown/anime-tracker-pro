import { BacklogClient } from './BacklogClient';
import { BacklogPageHeader } from './BacklogPageHeader';

export default async function BacklogPage() {
  // Server-side logic could go here (e.g. auth check)
  
  return (
    <>
      <BacklogPageHeader />
      <BacklogClient />
    </>
  );
}
