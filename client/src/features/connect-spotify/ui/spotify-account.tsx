import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import type { ReactNode } from 'react';

import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { usePlayer } from '@/entities/playback';
import { spotifyQueries, useSpotifyRepository } from '@/entities/spotify';
import type { SpotifyLogin } from '@/entities/spotify';
import { getErrorMessage } from '@/shared/api';
import { formatMoment } from '@/shared/lib/time';
import { Button, ConfirmDialog, QueryView, Status } from '@/shared/ui';

import styles from './spotify-account.module.css';

function who({ logged_in, display_name }: SpotifyLogin): string {
  if (!logged_in) {
    return 'Not logged in';
  }
  return display_name === null ? 'Logged in' : `Logged in as ${display_name}`;
}

function Summary({ login }: { readonly login: SpotifyLogin }): ReactNode {
  const { logged_in, authorized_at, missing_scopes, renewal_failed_at } = login;
  const whole = logged_in && renewal_failed_at === null && missing_scopes.length === 0;
  return (
    <p>
      <Status tone={whole ? 'ok' : 'warning'}>{who(login)}</Status>
      {authorized_at !== null && ` since ${formatMoment(authorized_at)}`}
    </p>
  );
}

/** A login made before the player serves the scans, but cannot play. */
function PlayerAccess({ login }: { readonly login: SpotifyLogin }): ReactNode {
  const { missing_player_scopes } = login;
  return missing_player_scopes.length === 0 ? null : (
    <p>
      The player needs a new login: this one lacks {missing_player_scopes.join(', ')}. Scans work as
      they are. Log in again to play here.
    </p>
  );
}

/** What the login allows, and what is wrong with it. */
function State({ login }: { readonly login: SpotifyLogin }): ReactNode {
  const { logged_in, scopes, missing_scopes, renewal_failed_at } = login;
  return (
    <>
      <Summary login={login} />
      {renewal_failed_at !== null && (
        <p>
          <Status tone="danger">
            Spotify refused to renew the login, {formatMoment(renewal_failed_at)}. Log in again.
          </Status>
        </p>
      )}
      {logged_in && <p className={styles.note}>It allows: {scopes.join(', ') || 'nothing'}.</p>}
      {logged_in && missing_scopes.length > 0 && (
        <p>It lacks: {missing_scopes.join(', ')}. Log in again to grant them.</p>
      )}
      <PlayerAccess login={login} />
    </>
  );
}

/** Where Spotify has to return to, and why a login cannot be started from here. */
function ReturnAddress({ address }: { readonly address: string }): ReactNode {
  const { origin } = new URL(address);
  return (
    <>
      <p className={styles.note}>
        In the Spotify developer dashboard, the app must list this under Redirect URIs, exactly:{' '}
        <code className={styles.address}>{address}</code>
      </p>
      {origin !== window.location.origin && (
        <p>
          <Status tone="warning">
            Spotify would return to {origin}, but the client is open at {window.location.origin}.
            Open it there to log in.
          </Status>
        </p>
      )}
    </>
  );
}

const canReturnHere = (address: string | null): boolean =>
  address !== null && new URL(address).origin === window.location.origin;

function LogOut(): ReactNode {
  const repository = useSpotifyRepository();
  const overview = useOverviewRepository();
  const player = usePlayer();
  const client = useQueryClient();
  const [asking, setAsking] = useState(false);
  const forget = useMutation({
    mutationFn: () => repository.forget(),
    onSuccess: async () => {
      setAsking(false);
      // The player holds a token of the login that is gone.
      player.reset();
      await client.invalidateQueries(spotifyQueries.login(repository));
      await client.invalidateQueries(overviewQueries.current(overview));
    },
  });
  return (
    <>
      <Button
        variant="danger"
        onClick={() => {
          setAsking(true);
        }}
      >
        Log out
      </Button>
      {forget.isError && (
        <p role="alert" className={styles.error}>
          {getErrorMessage(forget.error)}
        </p>
      )}
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title="Log out of Spotify?"
        description="The stored login is deleted, for the command line too. Jobs about your library fail until you log in again."
        confirmLabel="Log out"
        danger
        pending={forget.isPending}
        onConfirm={() => {
          forget.mutate();
        }}
      />
    </>
  );
}

function Account({ login }: { readonly login: SpotifyLogin }): ReactNode {
  const repository = useSpotifyRepository();
  const start = useMutation({
    mutationFn: () => repository.start(),
    onSuccess: (url) => {
      window.location.assign(url);
    },
  });
  const { missing_variables, redirect_uri, logged_in } = login;
  const blocked = missing_variables.length > 0 || !canReturnHere(redirect_uri);
  return (
    <div className={styles.account}>
      <State login={login} />
      {missing_variables.length > 0 && (
        <p>To log in from here, set {missing_variables.join(' and ')} on the server.</p>
      )}
      {redirect_uri !== null && <ReturnAddress address={redirect_uri} />}
      <div className={styles.keys}>
        <Button
          disabled={blocked || start.isPending}
          onClick={() => {
            start.mutate();
          }}
        >
          {logged_in ? 'Log in again' : 'Log in to Spotify'}
        </Button>
        {logged_in && <LogOut />}
      </div>
      {start.isError && (
        <p role="alert" className={styles.error}>
          {getErrorMessage(start.error)}
        </p>
      )}
    </div>
  );
}

/** The login to Spotify: who, what it allows, and the ways in and out. */
export function SpotifyAccount(): ReactNode {
  const login = useQuery(spotifyQueries.login(useSpotifyRepository()));
  return (
    <QueryView query={login} loading="Loading the login" failure="Could not load the login">
      {(data) => <Account login={data} />}
    </QueryView>
  );
}
