import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import type { ReactNode } from 'react';
import { useEffect } from 'react';

import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { spotifyQueries, useSpotifyRepository } from '@/entities/spotify';
import type { SpotifyReturn } from '@/entities/spotify';
import { getErrorMessage } from '@/shared/api';
import { Spinner, Status } from '@/shared/ui';

import styles from './spotify-callback-page.module.css';

/** Hands what Spotify sent back to the server, once, and says how it went. */
function Finish({ sent }: { readonly sent: SpotifyReturn }): ReactNode {
  const repository = useSpotifyRepository();
  const overview = useOverviewRepository();
  const client = useQueryClient();
  const finish = useQuery(spotifyQueries.finish(repository, sent));
  useEffect(() => {
    if (finish.isSuccess) {
      void client.invalidateQueries(spotifyQueries.login(repository));
      void client.invalidateQueries(overviewQueries.current(overview));
    }
  }, [finish.isSuccess, client, repository, overview]);
  if (finish.isError) {
    return (
      <p role="alert">
        <Status tone="danger">{getErrorMessage(finish.error)}</Status>
      </p>
    );
  }
  return finish.isSuccess ? (
    <p>
      <Status tone="ok">You are logged in to Spotify.</Status>
    </p>
  ) : (
    <Spinner label="Finishing the login" />
  );
}

/** The page Spotify returns to after a login. */
export function SpotifyCallbackPage({ sent }: { readonly sent: SpotifyReturn | null }): ReactNode {
  return (
    <div className={styles.page}>
      <h1>Spotify login</h1>
      {sent === null ? <p>There is no login to finish here.</p> : <Finish sent={sent} />}
      <p>
        <Link to="/settings">Back to the settings</Link>
      </p>
    </div>
  );
}
